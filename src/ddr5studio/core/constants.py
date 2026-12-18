"""Форматы DDR5 SPD, XMP 3.0 и AMD EXPO.

Смещения взяты из JESD400-5 (DDR5 SPD) и открытых описаний блоков
XMP 3.0 / EXPO. Все многобайтовые поля — little-endian.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

Format = Literal["xmp", "expo"]

SPD_SIZE = 1024
SPD_MEMORY_TYPE_DDR5 = 0x12

XMP_HEADER_OFFSET = 0x280
XMP_HEADER_SIZE = 0x40
XMP_PROFILE_SIZE = 0x40
XMP_MAGIC = b"\x0c\x4a"
XMP_VERSION = 0x30

EXPO_HEADER_OFFSET = 0x340
EXPO_HEADER_SIZE = 0x80
EXPO_PROFILE_SIZE = 0x28
EXPO_MAGIC = b"EXPO"
EXPO_VERSION = 0x10

# Слоты XMP 3.0. Слоты 3 и 4 физически пересекаются с блоком EXPO
# (0x340..0x3BF), поэтому при наличии EXPO они недоступны.
XMP_SLOT_OFFSETS = (0x2C0, 0x300, 0x340, 0x380, 0x3C0)
EXPO_HEADER_AND_SLOTS = (0x340, 0x3C0)  # [начало, конец)


@dataclass(frozen=True)
class SlotId:
    fmt: Format
    index: int  # 1..5 для XMP, 1..2 для EXPO

    @property
    def key(self) -> str:
        return f"{self.fmt}{self.index}"

    @property
    def label(self) -> str:
        return f"XMP {self.index}" if self.fmt == "xmp" else f"EXPO {self.index}"

    @property
    def format_label(self) -> str:
        return "XMP 3.0" if self.fmt == "xmp" else "AMD EXPO"


XMP_SLOTS = tuple(SlotId("xmp", i) for i in range(1, 6))
EXPO_SLOTS = tuple(SlotId("expo", i) for i in range(1, 3))
ALL_SLOTS = XMP_SLOTS + EXPO_SLOTS
SLOT_BY_KEY = {s.key: s for s in ALL_SLOTS}


def slot_profile_offset(slot: SlotId) -> int:
    if slot.fmt == "xmp":
        return XMP_SLOT_OFFSETS[slot.index - 1]
    return EXPO_HEADER_OFFSET + 10 + (slot.index - 1) * EXPO_PROFILE_SIZE


@dataclass(frozen=True)
class TimingSpec:
    key: str
    label: str
    unit: Literal["ps", "ns"]
    xmp_offset: int
    expo_offset: int
    primary: bool = False
    hint: str = ""

    @property
    def scale(self) -> int:
        """Во сколько раз единица хранения больше пикосекунды."""
        return 1000 if self.unit == "ns" else 1


# Порядок совпадает с логическими группами интерфейса.
TIMING_SPECS: tuple[TimingSpec, ...] = (
    TimingSpec("tAA", "tAA / CL", "ps", 13, 6, True, "Задержка чтения — определяет CL в тактах"),
    TimingSpec("tRCD", "tRCD", "ps", 15, 8, True, "RAS to CAS Delay"),
    TimingSpec("tRP", "tRP", "ps", 17, 10, True, "RAS Precharge"),
    TimingSpec("tRAS", "tRAS", "ps", 19, 12, True, "Active to Precharge"),
    TimingSpec("tRC", "tRC", "ps", 21, 14, True, "Row Cycle Time"),
    TimingSpec("tWR", "tWR", "ps", 23, 16, True, "Write Recovery Time"),
    TimingSpec("tRFC1", "tRFC1", "ns", 25, 18, False, "Refresh Cycle, normal"),
    TimingSpec("tRFC2", "tRFC2", "ns", 27, 20, False, "Refresh Cycle, fine granularity"),
    TimingSpec("tRFCsb", "tRFCsb", "ns", 29, 22, False, "Same-bank refresh cycle"),
    TimingSpec("tRRD_L", "tRRD_L", "ps", 31, 24, False, "ACT to ACT, same bank group"),
    TimingSpec("tCCD_L", "tCCD_L", "ps", 46, 26, False, "CAS to CAS, same bank group"),
    TimingSpec("tCCD_L_WR", "tCCD_L_WR", "ps", 34, 28, False, "Write to write, same bank group"),
    TimingSpec("tCCD_L_WR2", "tCCD_L_WR2", "ps", 37, 30, False, "Write to write, second write"),
    TimingSpec("tFAW", "tFAW", "ps", 52, 32, False, "Four Activate Window"),
    TimingSpec("tCCD_L_WTR", "tCCD_L_WTR", "ps", 40, 34, False, "Write to read, same bank group"),
    TimingSpec("tCCD_S_WTR", "tCCD_S_WTR", "ps", 43, 36, False, "Write to read, different bank group"),
    TimingSpec("tRTP", "tRTP", "ps", 49, 38, False, "Read to Precharge"),
)
TIMING_BY_KEY = {s.key: s for s in TIMING_SPECS}
PRIMARY_KEYS = tuple(s.key for s in TIMING_SPECS if s.primary)
SECONDARY_KEYS = tuple(s.key for s in TIMING_SPECS if not s.primary)

# Байты «нижнего предела» (lower limit) есть только в XMP-профиле.
XMP_LOWER_LIMIT_OFFSETS: dict[str, int] = {
    "tRRD_L": 33,
    "tCCD_L_WR": 36,
    "tCCD_L_WR2": 39,
    "tCCD_L_WTR": 42,
    "tCCD_S_WTR": 45,
    "tCCD_L": 48,
    "tRTP": 51,
    "tFAW": 54,
}

XMP_NAME_OFFSETS = (14, 30, 46)
XMP_ENABLED_BYTE = XMP_HEADER_OFFSET + 3
EXPO_ENABLED_BYTE = EXPO_HEADER_OFFSET + 5

# Базовый блок JEDEC (байты 0..127).
@dataclass(frozen=True)
class BaseTimingSpec:
    key: str
    label: str
    offset: int
    unit: Literal["ps", "ns"]
    group: Literal["primary", "trfc_sr", "trfc_dr", "secondary"]
    hint: str = ""

    @property
    def scale(self) -> int:
        return 1000 if self.unit == "ns" else 1


BASE_TIMING_SPECS: tuple[BaseTimingSpec, ...] = (
    BaseTimingSpec("tAA", "tAA / CL", 30, "ps", "primary"),
    BaseTimingSpec("tRCD", "tRCD", 32, "ps", "primary"),
    BaseTimingSpec("tRP", "tRP", 34, "ps", "primary"),
    BaseTimingSpec("tRAS", "tRAS", 36, "ps", "primary"),
    BaseTimingSpec("tRC", "tRC", 38, "ps", "primary"),
    BaseTimingSpec("tWR", "tWR", 40, "ps", "primary"),
    BaseTimingSpec("tRFC1_slr", "tRFC1 · 1 rank", 42, "ns", "trfc_sr"),
    BaseTimingSpec("tRFC2_slr", "tRFC2 · 1 rank", 44, "ns", "trfc_sr"),
    BaseTimingSpec("tRFCsb_slr", "tRFCsb · 1 rank", 46, "ns", "trfc_sr"),
    BaseTimingSpec("tRFC1_dlr", "tRFC1 · 2 ranks", 48, "ns", "trfc_dr"),
    BaseTimingSpec("tRFC2_dlr", "tRFC2 · 2 ranks", 50, "ns", "trfc_dr"),
    BaseTimingSpec("tRFCsb_dlr", "tRFCsb · 2 ranks", 52, "ns", "trfc_dr"),
    BaseTimingSpec("tRRD_L", "tRRD_L", 70, "ps", "secondary"),
    BaseTimingSpec("tCCD_L", "tCCD_L", 73, "ps", "secondary"),
    BaseTimingSpec("tCCD_L_WR", "tCCD_L_WR", 76, "ps", "secondary"),
    BaseTimingSpec("tCCD_L_WR2", "tCCD_L_WR2", 79, "ps", "secondary"),
    BaseTimingSpec("tFAW", "tFAW", 82, "ps", "secondary"),
    BaseTimingSpec("tCCD_L_WTR", "tCCD_L_WTR", 85, "ps", "secondary"),
    BaseTimingSpec("tCCD_S_WTR", "tCCD_S_WTR", 88, "ps", "secondary"),
    BaseTimingSpec("tRTP", "tRTP", 91, "ps", "secondary"),
    BaseTimingSpec("tCCD_M", "tCCD_M", 94, "ps", "secondary"),
    BaseTimingSpec("tCCD_M_WR", "tCCD_M_WR", 97, "ps", "secondary"),
    BaseTimingSpec("tCCD_M_WTR", "tCCD_M_WTR", 100, "ps", "secondary"),
)
BASE_TIMING_BY_KEY = {s.key: s for s in BASE_TIMING_SPECS}

BASE_MODULE_TYPES = {
    0: "Reserved",
    1: "RDIMM",
    2: "UDIMM",
    3: "SODIMM",
    4: "LRDIMM",
    5: "CUDIMM",
    6: "CSODIMM",
    7: "MRDIMM",
    8: "CAMM2",
    10: "DDIMM",
    11: "Solder-down",
}
BASE_DENSITIES_GB = (0, 4, 8, 12, 16, 24, 32, 48, 64)
BASE_DEVICE_WIDTHS = (4, 8, 16, 32)
BASE_ROW_ADDRESSES = (16, 17, 18)
BASE_COLUMN_ADDRESSES = (10, 11)
BASE_BANK_GROUPS = (1, 2, 4, 8)
BASE_BANKS_PER_GROUP = (1, 2, 4)

# Общеупотребительные частоты DDR5 (MT/s). Пользователь может ввести и свою.
SPEED_PRESETS = (4800, 5200, 5600, 6000, 6200, 6400, 6800, 7000, 7200, 7600, 8000, 8400, 8800, 9200, 9600)
MIN_SPEED = 2000
MAX_SPEED = 12000
DEFAULT_CL_MIN = 20
DEFAULT_CL_MAX = 98


def nominal_rate_from_tck(tck_ps: int) -> int:
    """Номинальная частота DDR5 (MT/s) из целого tCK в пикосекундах."""
    if tck_ps <= 0:
        return 0
    raw = 2_000_000.0 / tck_ps
    return int(round(raw / 100.0) * 100)


def tck_from_rate(rate_mt: int) -> int:
    """Целое значение tCK (пс) для частоты в MT/s."""
    if rate_mt <= 0:
        return 0
    return max(1, int(round(2_000_000.0 / rate_mt)))


def is_xmp_slot_blocked_by_expo(slot: SlotId, expo_present: bool) -> bool:
    return expo_present and slot.fmt == "xmp" and slot.index in (3, 4)

