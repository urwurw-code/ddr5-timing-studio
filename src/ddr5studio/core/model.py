"""Модели данных: профиль XMP/EXPO, конвертация и проверки."""
from __future__ import annotations

import base64
import copy
from dataclasses import dataclass, field
from typing import Any

from .constants import (
    ALL_SLOTS,
    EXPO_SLOTS,
    PRIMARY_KEYS,
    SECONDARY_KEYS,
    TIMING_BY_KEY,
    TIMING_SPECS,
    XMP_LOWER_LIMIT_OFFSETS,
    XMP_SLOTS,
    Format,
    SlotId,
    nominal_rate_from_tck,
)
from .crc import crc16_xmodem, get_u16le, put_u16le
from .units import (
    approximate_latency_ns,
    byte_to_voltage,
    cl_is_valid,
    cls_to_mask,
    effective_cl,
    encode_voltage_mv,
    even_ceil_cl,
    mask_to_cls,
    time_to_ticks,
    voltage_to_byte,
)

PROFILE_SCHEMA = "ddr5studio/profile/2.0"


@dataclass(frozen=True)
class Issue:
    level: str  # "error" | "warning" | "info"
    code: str
    message: str
    scope: str = ""

    def to_dict(self) -> dict[str, str]:
        return {"level": self.level, "code": self.code, "message": self.message, "scope": self.scope}


@dataclass
class Profile:
    """Профиль XMP 3.0 или EXPO в терминах сырых полей SPD.

    Времена tAA..tWR, tRRD_L..tRTP хранятся в пикосекундах,
    tRFC1/tRFC2/tRFCsb — в наносекундах (как в блоках XMP/EXPO).
    """

    slot: SlotId
    tck_ps: int = 0
    timings: dict[str, int] = field(default_factory=dict)
    vdd_mv: int = 1100
    vddq_mv: int = 1100
    vpp_mv: int = 1800
    vmemctrl_mv: int = 1100
    name: str = ""
    enabled: bool = True
    cl_mask: int = 0
    command_rate: int = 2
    boost_flags: int = 0
    lowers: dict[str, int] = field(default_factory=dict)
    raw_block: bytes = b""
    crc_ok: bool = True

    def __post_init__(self) -> None:
        # Гарантируем наличие всех полей, даже если профиль пришёл из JSON.
        for spec in TIMING_SPECS:
            self.timings.setdefault(spec.key, 0)
        if self.slot.fmt == "xmp":
            for key in XMP_LOWER_LIMIT_OFFSETS:
                self.lowers.setdefault(key, 0)

    @property
    def fmt(self) -> Format:
        return self.slot.fmt

    @property
    def label(self) -> str:
        return self.slot.label

    @property
    def data_rate(self) -> int:
        return nominal_rate_from_tck(self.tck_ps)

    @property
    def is_meaningful(self) -> bool:
        if self.tck_ps > 0 and self.timings.get("tAA", 0) > 0:
            return True
        # Частично заполненный/повреждённый профиль тоже показываем.
        return any(self.timings.values())

    @property
    def required_cl(self) -> int:
        return time_to_ticks(self.timings.get("tAA", 0), self.tck_ps) if self.tck_ps else 0

    @property
    def cl_ticks(self) -> int:
        """Эффективный CL: для XMP учитывает маску поддерживаемых CL."""
        if not self.tck_ps:
            return 0
        _, eff = effective_cl(self.timings.get("tAA", 0), self.tck_ps, self.cl_mask if self.fmt == "xmp" else 0)
        return eff

    @property
    def supported_cls(self) -> list[int]:
        return mask_to_cls(self.cl_mask) if self.fmt == "xmp" else []

    @property
    def cl_ns(self) -> float:
        return approximate_latency_ns(self.cl_ticks, self.tck_ps) if self.tck_ps else 0.0

    @property
    def display_name(self) -> str:
        if self.name:
            return self.name
        return f"{self.label} · {self.data_rate} MT/s · CL {self.cl_ticks}"

    @property
    def is_named_slot(self) -> bool:
        return self.slot.fmt == "xmp" and self.slot.index in (1, 2, 3)

    def clone(self) -> "Profile":
        return copy.deepcopy(self)

    def ticks_for(self, key: str) -> int:
        return time_to_ticks(self.time_ps(key), self.tck_ps) if self.tck_ps else 0

    def time_ps(self, key: str) -> int:
        """Время поля в пикосекундах."""
        spec = TIMING_BY_KEY.get(key)
        if spec is None:
            return 0
        return int(self.timings.get(key, 0)) * spec.scale

    def time_ns(self, key: str) -> float:
        return self.time_ps(key) / 1000.0

    def serialize(self) -> bytes:
        """Сериализовать профиль в 64-байтный XMP или 40-байтный EXPO блок."""
        spec_cls = TIMING_BY_KEY
        if self.fmt == "xmp":
            raw = bytearray(self.raw_block if len(self.raw_block) == 0x40 else bytes(0x40))
            raw[0] = voltage_to_byte(self.vpp_mv)
            raw[1] = voltage_to_byte(self.vdd_mv)
            raw[2] = voltage_to_byte(self.vddq_mv)
            raw[4] = voltage_to_byte(self.vmemctrl_mv)
            put_u16le(raw, 5, self.tck_ps)
            raw[7:12] = int(self.cl_mask & ((1 << 40) - 1)).to_bytes(5, "little")
            for spec in TIMING_SPECS:
                put_u16le(raw, spec.xmp_offset, int(self.timings.get(spec.key, 0)))
            for key, off in XMP_LOWER_LIMIT_OFFSETS.items():
                raw[off] = int(self.lowers.get(key, 0)) & 0xFF
            raw[59] = self.boost_flags & 0xFF
            raw[60] = self.command_rate & 0x0F
            put_u16le(raw, 62, crc16_xmodem(raw[:62]))
            return bytes(raw)
        raw = bytearray(self.raw_block if len(self.raw_block) == 0x28 else bytes(0x28))
        raw[0] = voltage_to_byte(self.vdd_mv)
        raw[1] = voltage_to_byte(self.vddq_mv)
        raw[2] = voltage_to_byte(self.vpp_mv)
        put_u16le(raw, 4, self.tck_ps)
        for spec in TIMING_SPECS:
            put_u16le(raw, spec.expo_offset, int(self.timings.get(spec.key, 0)))
        return bytes(raw)

    def to_dict(self, include_raw: bool = True) -> dict[str, Any]:
        result: dict[str, Any] = {
            "schema": PROFILE_SCHEMA,
            "format": self.fmt,
            "slot": self.slot.key,
            "name": self.name,
            "enabled": self.enabled,
            "tckPs": self.tck_ps,
            "dataRateMtS": self.data_rate,
            "clTicks": self.cl_ticks,
            "clNs": round(self.cl_ns, 3),
            "timingsRaw": {s.key: int(self.timings.get(s.key, 0)) for s in TIMING_SPECS},
            "timingUnits": {s.key: s.unit for s in TIMING_SPECS},
            "timingsTicks": {s.key: self.ticks_for(s.key) for s in TIMING_SPECS},
            "voltagesMv": {
                "vdd": self.vdd_mv,
                "vddq": self.vddq_mv,
                "vpp": self.vpp_mv,
                "vmemctrl": self.vmemctrl_mv,
            },
            "commandRate": self.command_rate,
            "clSupported": self.supported_cls,
            "clMask": f"0x{self.cl_mask:010x}",
            "lowerLimits": dict(self.lowers),
            "boostFlags": self.boost_flags,
        }
        if include_raw:
            result["rawBlockB64"] = base64.b64encode(self.serialize()).decode("ascii")
        return result

    @classmethod
    def from_dict(cls, data: dict[str, Any], slot: SlotId | None = None) -> "Profile":
        fmt = data.get("format", slot.fmt if slot else "xmp")
        key = data.get("slot", slot.key if slot else f"{fmt}1")
        if slot is None:
            slot = next((s for s in ALL_SLOTS if s.key == key), None)
            if slot is None:
                idx = int(data.get("index", 1))
                slot = SlotId(fmt, max(1, min(5 if fmt == "xmp" else 2, idx)))
        timings = {s.key: int((data.get("timingsRaw") or {}).get(s.key, 0)) for s in TIMING_SPECS}
        volts = data.get("voltagesMv") or {}
        lowers = {k: int(v) for k, v in (data.get("lowerLimits") or {}).items() if k in XMP_LOWER_LIMIT_OFFSETS}
        raw = b""
        if data.get("rawBlockB64"):
            try:
                raw = base64.b64decode(data["rawBlockB64"])
            except Exception:
                raw = b""
        return cls(
            slot=slot,
            tck_ps=int(data.get("tckPs", 0)),
            timings=timings,
            vdd_mv=int(volts.get("vdd", 1100)),
            vddq_mv=int(volts.get("vddq", 1100)),
            vpp_mv=int(volts.get("vpp", 1800)),
            vmemctrl_mv=int(volts.get("vmemctrl", 1100)),
            name=str(data.get("name", "")),
            enabled=bool(data.get("enabled", True)),
            cl_mask=int(str(data.get("clMask", "0")), 0) if isinstance(data.get("clMask"), str) else int(data.get("clMask") or 0),
            command_rate=int(data.get("commandRate", 2)),
            boost_flags=int(data.get("boostFlags", 0)),
            lowers=lowers,
            raw_block=raw,
            crc_ok=True,
        )


def _raw_has_data(raw: bytes) -> bool:
    return len(raw) == 0x40 and any(raw[:62])


def decode_xmp_profile(raw: bytes, slot: SlotId, enabled_bits: int, name: str = "") -> Profile | None:
    if len(raw) != 0x40 or not _raw_has_data(raw):
        return None
    timings = {s.key: get_u16le(raw, s.xmp_offset) for s in TIMING_SPECS}
    lowers = {key: raw[off] for key, off in XMP_LOWER_LIMIT_OFFSETS.items()}
    if slot.index <= 3:
        enabled = bool(enabled_bits & (1 << (slot.index - 1)))
    else:
        enabled = True
    return Profile(
        slot=slot,
        tck_ps=get_u16le(raw, 5),
        timings=timings,
        vdd_mv=byte_to_voltage(raw[1]),
        vddq_mv=byte_to_voltage(raw[2]),
        vpp_mv=byte_to_voltage(raw[0]),
        vmemctrl_mv=byte_to_voltage(raw[4]),
        name=(name or "") if slot.index <= 3 else "",
        enabled=enabled,
        cl_mask=int.from_bytes(raw[7:12], "little"),
        command_rate=raw[60] & 0x0F,
        boost_flags=raw[59],
        lowers=lowers,
        raw_block=raw,
        crc_ok=get_u16le(raw, 62) == crc16_xmodem(raw[:62]),
    )


def decode_expo_profile(raw: bytes, slot: SlotId, enabled_bits: int, block_crc_ok: bool = True) -> Profile | None:
    if len(raw) != 0x28 or not any(raw):
        return None
    timings = {s.key: get_u16le(raw, s.expo_offset) for s in TIMING_SPECS}
    return Profile(
        slot=slot,
        tck_ps=get_u16le(raw, 4),
        timings=timings,
        vdd_mv=byte_to_voltage(raw[0]),
        vddq_mv=byte_to_voltage(raw[1]),
        vpp_mv=byte_to_voltage(raw[2]),
        vmemctrl_mv=1100,
        name="",
        enabled=bool(enabled_bits & (1 << (slot.index - 1))),
        cl_mask=0,
        command_rate=0,
        boost_flags=0,
        lowers={},
        raw_block=raw,
        crc_ok=block_crc_ok,
    )


def convert_profile(profile: Profile, dest: SlotId) -> Profile:
    """Сконвертировать профиль для слота другого формата.

    Общие тайминги и напряжения переносятся без изменения физического времени.
    XMP -> EXPO: теряются маска CL, Command Rate, lower limits и XMP-флаги.
    EXPO -> XMP: Command Rate = 2N, маска содержит вычисленный CL.
    """
    if profile.fmt == dest.fmt:
        result = profile.clone()
        result.slot = dest
        # Байты, не описанные моделью, переносим без изменений: XMP-блок
        # копируется в другой слот того же формата бит-в-бит (CRC обновится
        # при сериализации).
        result.crc_ok = True
        return result

    result = profile.clone()
    result.slot = dest
    result.raw_block = b""
    result.crc_ok = True
    result.enabled = True
    if dest.fmt == "xmp":
        result.name = ""
        result.cl_mask = 0
        required = result.required_cl
        cl = even_ceil_cl(required) if required > 0 else 0
        result.cl_mask = cls_to_mask([cl]) if cl else 0
        result.command_rate = 2  # JEDEC-безопасный 2N
        result.boost_flags = 0
        result.vmemctrl_mv = result.vmemctrl_mv or 1100
        for key in XMP_LOWER_LIMIT_OFFSETS:
            result.lowers.setdefault(key, 0)
    else:
        result.name = ""
        result.cl_mask = 0
        result.command_rate = 0
        result.boost_flags = 0
        result.lowers = {}
        result.vmemctrl_mv = 1100
    return result


def rename_for_new_slot(profile: Profile, dest: SlotId, source_title: str = "") -> Profile:
    """Имя нового XMP-профиля после копирования/конвертации."""
    result = profile.clone()
    result.slot = dest
    if dest.fmt == "xmp" and dest.index <= 3:
        if not result.name:
            cl = result.cl_ticks
            result.name = f"{'EXPO' if profile.fmt == 'expo' else 'XMP'} {result.data_rate} CL{cl}"[:16].rstrip()
        if len(result.name.encode("ascii", "replace")) > 16:
            result.name = result.name.encode("ascii", "replace")[:16].decode("ascii").rstrip(" ?")
    elif dest.fmt == "expo":
        result.name = ""
    return result


def validate_profile(profile: Profile) -> list[Issue]:
    """Проверить профиль перед записью. Возвращает ошибки и предупреждения."""
    issues: list[Issue] = []
    scope = profile.label

    def add(level: str, code: str, message: str) -> None:
        issues.append(Issue(level, code, message, scope))

    if profile.tck_ps < 200 or profile.tck_ps > 3000:
        add("error", "tck.range", f"tCK = {profile.tck_ps} пс вне допустимого диапазона DDR5.")
    rate = profile.data_rate
    if profile.tck_ps and not (2000 <= rate <= 13000):
        add("warning", "rate.unusual", f"Необычная частота {rate} MT/s.")
    if not profile.is_meaningful:
        add("error", "profile.empty", "Профиль не содержит данных.")
        return issues

    for spec in TIMING_SPECS:
        if spec.primary and profile.timings.get(spec.key, 0) <= 0:
            add("error", "timing.zero", f"{spec.label} не задан (0).")
    if profile.fmt == "xmp":
        mask = profile.cl_mask
        req = profile.required_cl
        supported = mask_to_cls(mask)
        if not supported:
            add("warning", "cl.mask_empty", "Маска поддерживаемых CL пуста.")
        elif not any(cl >= req for cl in supported):
            add("error", "cl.mask_too_low", f"Маска CL не покрывает требуемые {req} тактов (tAA).")
        elif profile.cl_ticks % 2 != 0:
            add("warning", "cl.odd", f"Эффективный CL={profile.cl_ticks} нечётный.")
        if profile.cl_ticks < 20 or profile.cl_ticks > 98:
            add("error", "cl.range", f"CL={profile.cl_ticks} вне диапазона 20..98.")
        if profile.command_rate == 0:
            add("info", "cr.undefined", "Command Rate не задан (0) — прошивка выберет значение по умолчанию.")
        elif not 1 <= profile.command_rate <= 3:
            add("warning", "cr.range", f"Command Rate {profile.command_rate}N вне типичного диапазона 1N..3N.")
    else:
        if profile.cl_ticks and profile.cl_ticks % 2:
            add("warning", "cl.odd", f"Расчётный CL={profile.cl_ticks} нечётный.")
        if not 20 <= profile.cl_ticks <= 98:
            add("error", "cl.range", f"Расчётный CL={profile.cl_ticks} вне диапазона 20..98.")
    if profile.cl_ticks and profile.cl_ticks < 20:
        add("error", "cl.low", f"CL={profile.cl_ticks} ниже минимального 20.")

    def raw(key: str) -> int:
        return profile.timings.get(key, 0)

    if 0 < raw("tRC") < raw("tRAS") + raw("tRP"):
        add("error", "rc.order", "tRC меньше tRAS + tRP.")
    if raw("tRAS") and raw("tRAS") < raw("tRCD"):
        add("warning", "ras.order", "tRAS меньше tRCD — проверьте значение.")
    if 0 < raw("tRFC1") < raw("tRFC2"):
        add("warning", "rfc.order", "tRFC1 меньше tRFC2.")
    if 0 < raw("tRFC2") < raw("tRFCsb"):
        add("warning", "rfc.order", "tRFC2 меньше tRFCsb.")
    if raw("tRFC1") and not 50 <= raw("tRFC1") <= 1200:
        add("warning", "rfc.range", f"tRFC1 = {raw('tRFC1')} нс выглядит необычно.")
    for key in ("tAA", "tRCD", "tRP", "tRAS", "tRC", "tWR", "tFAW"):
        v = raw(key)
        if v and not 500 <= v <= 100000:
            add("warning", "timing.range", f"{key} = {v} пс выглядит необычно.")

    for key, val, lo, hi in (
        ("VDD", profile.vdd_mv, 900, 1800),
        ("VDDQ", profile.vddq_mv, 900, 1800),
        ("VPP", profile.vpp_mv, 1400, 2600),
    ):
        if not lo <= val <= hi:
            add("warning", "voltage.range", f"{key} = {val} мВ вне типичного диапазона {lo}..{hi} мВ.")
        if key in ("VDD", "VDDQ") and val > 1600:
            add("warning", "voltage.high", f"{key} = {val} мВ — высокое напряжение, нужен хороший обдув.")
    if profile.fmt == "xmp" and not 800 <= profile.vmemctrl_mv <= 1500:
        add("warning", "voltage.range", f"VPP-MEMCTRL = {profile.vmemctrl_mv} мВ вне типичного диапазона.")
    if not profile.crc_ok:
        add("warning", "crc.invalid", "CRC профиля не совпадает; при сохранении будет пересчитана.")
    return issues


def profile_change_summary(before: Profile, after: Profile) -> list[tuple[str, int, int]]:
    """Список (ключ, старое, новое) для изменившихся сырых полей."""
    changes: list[tuple[str, int, int]] = []
    if before.tck_ps != after.tck_ps:
        changes.append(("tCK", before.tck_ps, after.tck_ps))
    for spec in TIMING_SPECS:
        old, new = before.timings.get(spec.key, 0), after.timings.get(spec.key, 0)
        if old != new:
            changes.append((spec.key, old, new))
    if before.cl_mask != after.cl_mask:
        changes.append(("CL mask", before.cl_mask, after.cl_mask))
    return changes
