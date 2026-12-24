"""Чтение, изменение и атомарная запись 1024-байтных дампов DDR5 SPD."""
from __future__ import annotations

import copy
import os
import tempfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .constants import (
    ALL_SLOTS,
    BASE_BANK_GROUPS,
    BASE_BANKS_PER_GROUP,
    BASE_COLUMN_ADDRESSES,
    BASE_DENSITIES_GB,
    BASE_DEVICE_WIDTHS,
    BASE_MODULE_TYPES,
    BASE_ROW_ADDRESSES,
    BASE_TIMING_BY_KEY,
    BASE_TIMING_SPECS,
    EXPO_ENABLED_BYTE,
    EXPO_HEADER_AND_SLOTS,
    EXPO_HEADER_OFFSET,
    EXPO_HEADER_SIZE,
    EXPO_MAGIC,
    EXPO_PROFILE_SIZE,
    EXPO_SLOTS,
    EXPO_VERSION,
    SPD_MEMORY_TYPE_DDR5,
    SPD_SIZE,
    TIMING_SPECS,
    XMP_ENABLED_BYTE,
    XMP_HEADER_OFFSET,
    XMP_HEADER_SIZE,
    XMP_MAGIC,
    XMP_NAME_OFFSETS,
    XMP_PROFILE_SIZE,
    XMP_SLOTS,
    XMP_VERSION,
    SlotId,
    is_xmp_slot_blocked_by_expo,
    nominal_rate_from_tck,
    slot_profile_offset,
    tck_from_rate,
)
from .crc import crc16_xmodem, get_u16le, get_u32le, put_u16le
from .model import (
    Issue,
    Profile,
    convert_profile,
    decode_expo_profile,
    decode_xmp_profile,
    rename_for_new_slot,
    validate_profile,
)
from .timing import MODE_LABELS, MODE_PRESERVE_NS, RECALC_MODES, recalc_profile
from .units import time_to_ticks, ticks_to_raw_unit

MODE_LABELS = MODE_LABELS  # re-export для удобства GUI


class SpdError(Exception):
    """Базовая ошибка операций с SPD."""


class SpdFormatError(SpdError, ValueError):
    pass


class SlotError(SpdError):
    pass


class SlotUnavailableError(SlotError):
    pass


class SlotConflictError(SlotError):
    pass


@dataclass
class TransferPreview:
    source_doc: "SpdFile"
    source_slot: SlotId
    dest_doc: "SpdFile"
    dest_slot: SlotId
    move: bool
    converted: bool
    source_name: str
    replaced_name: str | None
    removed: list[str]
    warnings: list[str] = field(default_factory=list)


@dataclass
class TransferResult:
    source_slot: SlotId
    dest_slot: SlotId
    dest_path: Path | None
    converted: bool
    moved: bool
    source_cleared: bool
    replaced_name: str | None
    removed: list[str]
    message: str


def _decode_ascii(raw: bytes) -> str:
    raw = raw.split(b"\0", 1)[0]
    return raw.decode("ascii", "replace").strip()


def _parse_hex2(value: str, caption: str) -> tuple[str, bytes]:
    """Разобрать 2-байтный идентификатор JEDEC (4 hex-цифры, необязательно 0x)."""
    text = str(value).strip().replace(" ", "").replace("\t", "")
    if text.lower().startswith("0x"):
        text = text[2:]
    if len(text) != 4 or any(ch not in "0123456789abcdefABCDEF" for ch in text):
        raise ValueError(f"{caption}: нужно ровно 4 шестнадцатеричные цифры (0–9, A–F), например 80AD.")
    raw = bytes.fromhex(text)
    return raw.hex().upper(), raw


def _ascii_name_bytes(name: str, length: int = 16) -> bytes:
    clean = name.replace("\0", " ").strip()
    encoded = clean.encode("ascii", "replace")
    return encoded[:length].ljust(length, b"\0")


def _is_ascii_printable(name: str) -> bool:
    return all(0x20 <= ord(ch) <= 0x7E for ch in name) and len(name.encode("ascii", "ignore")) <= 16


class SpdFile:
    """Редактируемый образ DDR5 SPD (1024 байта)."""

    def __init__(self, data: bytes | bytearray, path: str | Path | None = None) -> None:
        raw = bytes(data)
        if len(raw) != SPD_SIZE:
            raise SpdFormatError(
                f"Ожидается дамп DDR5 SPD размером {SPD_SIZE} байт, получено {len(raw)} байт."
            )
        if raw[2] != SPD_MEMORY_TYPE_DDR5:
            raise SpdFormatError(
                f"Это не DDR5 SPD: тип памяти 0x{raw[2]:02X} (ожидается 0x12). Поддерживается только DDR5."
            )
        self.data = bytearray(raw)
        self.path: Path | None = Path(path) if path else None

    @classmethod
    def from_file(cls, path: str | Path) -> "SpdFile":
        p = Path(path)
        try:
            raw = p.read_bytes()
        except OSError as exc:
            raise SpdError(f"Не удалось прочитать файл: {exc}") from exc
        return cls(raw, p)

    # ------------------------------------------------------------------ копии
    def snapshot(self) -> bytes:
        return bytes(self.data)

    def restore(self, snapshot: bytes) -> None:
        if len(snapshot) != SPD_SIZE:
            raise ValueError("Некорректный снимок SPD")
        self.data[:] = snapshot

    def clone(self) -> "SpdFile":
        return SpdFile(bytes(self.data), self.path)

    @property
    def file_name(self) -> str:
        return self.path.name if self.path else "Новый SPD"

    # --------------------------------------------------------------- заголовки
    @property
    def xmp_header_present(self) -> bool:
        return bytes(self.data[XMP_HEADER_OFFSET : XMP_HEADER_OFFSET + 2]) == XMP_MAGIC

    @property
    def expo_present(self) -> bool:
        return bytes(self.data[EXPO_HEADER_OFFSET : EXPO_HEADER_OFFSET + 4]) == EXPO_MAGIC

    @property
    def xmp_header_crc_ok(self) -> bool:
        if not self.xmp_header_present:
            return False
        return get_u16le(self.data, XMP_HEADER_OFFSET + 62) == crc16_xmodem(
            self.data[XMP_HEADER_OFFSET : XMP_HEADER_OFFSET + 62]
        )

    @property
    def expo_crc_ok(self) -> bool:
        if not self.expo_present:
            return False
        block = self.data[EXPO_HEADER_OFFSET : EXPO_HEADER_OFFSET + EXPO_HEADER_SIZE]
        return get_u16le(block, 126) == crc16_xmodem(block[:126])

    @property
    def xmp_enabled_bits(self) -> int:
        return int(self.data[XMP_ENABLED_BYTE]) if self.xmp_header_present else 0

    @property
    def expo_enabled_bits(self) -> int:
        return int(self.data[EXPO_ENABLED_BYTE]) if self.expo_present else 0

    @property
    def xmp_version(self) -> int:
        return int(self.data[XMP_HEADER_OFFSET + 2]) if self.xmp_header_present else 0

    @property
    def expo_version(self) -> int:
        return int(self.data[EXPO_HEADER_OFFSET + 4]) if self.expo_present else 0

    def xmp_name(self, index: int) -> str:
        if not self.xmp_header_present or not 1 <= index <= 3:
            return ""
        off = XMP_HEADER_OFFSET + XMP_NAME_OFFSETS[index - 1]
        return _decode_ascii(bytes(self.data[off : off + 16]))

    def _write_xmp_name(self, index: int, name: str) -> None:
        if not 1 <= index <= 3:
            return
        off = XMP_HEADER_OFFSET + XMP_NAME_OFFSETS[index - 1]
        self.data[off : off + 16] = _ascii_name_bytes(name, 16)

    # --------------------------------------------------------------- CRC/служебное
    def _update_base_crc(self) -> None:
        put_u16le(self.data, 510, crc16_xmodem(self.data[:510]))

    def _update_xmp_header_crc(self) -> None:
        if not self.xmp_header_present:
            return
        put_u16le(self.data, XMP_HEADER_OFFSET + 62, crc16_xmodem(self.data[XMP_HEADER_OFFSET : XMP_HEADER_OFFSET + 62]))

    def _update_expo_crc(self) -> None:
        if not self.expo_present:
            return
        put_u16le(self.data, EXPO_HEADER_OFFSET + 126, crc16_xmodem(self.data[EXPO_HEADER_OFFSET : EXPO_HEADER_OFFSET + 126]))

    def recalc_all_crcs(self) -> None:
        """Пересчитать все контрольные суммы, которые присутствуют в образе.

        Помимо JEDEC/XMP-заголовка/EXPO пересчитываются CRC уже распознанных
        XMP-профилей. Пустые слоты и «мусор» в неиспользуемых слотах XMP 4/5
        не трогаются: иначе случайные данные можно было бы превратить в
        формально валидный профиль.
        """
        self._update_base_crc()
        for slot in XMP_SLOTS:
            prof = self.get_profile(slot)
            if prof is None:
                continue
            raw = bytearray(prof.raw_block)
            if len(raw) != XMP_PROFILE_SIZE:
                continue
            put_u16le(raw, 62, crc16_xmodem(raw[:62]))
            off = slot_profile_offset(slot)
            self.data[off : off + XMP_PROFILE_SIZE] = raw
        self._update_xmp_header_crc()
        self._update_expo_crc()

    # ---------------------------------------------------------------- профили
    def list_profiles(self) -> list[Profile]:
        profiles: list[Profile] = []
        for slot in ALL_SLOTS:
            p = self.get_profile(slot)
            if p is not None:
                profiles.append(p)
        return profiles

    def get_profile(self, slot: SlotId) -> Profile | None:
        if slot.fmt == "xmp":
            if not self.xmp_header_present:
                return None
            if is_xmp_slot_blocked_by_expo(slot, self.expo_present):
                return None
            off = slot_profile_offset(slot)
            raw = bytes(self.data[off : off + XMP_PROFILE_SIZE])
            name = self.xmp_name(slot.index) if slot.index <= 3 else ""
            p = decode_xmp_profile(raw, slot, self.xmp_enabled_bits, name)
            if p is None:
                return None
            if slot.index >= 4:
                # XMP 4–5 не имеют бита включения в заголовке: признаком
                # существования служит валидная CRC и непустые данные.
                return p if p.crc_ok else None
            enabled = bool(self.xmp_enabled_bits & (1 << (slot.index - 1)))
            if p.crc_ok or enabled:
                return p
            return None
        if not self.expo_present:
            return None
        off = slot_profile_offset(slot)
        raw = bytes(self.data[off : off + EXPO_PROFILE_SIZE])
        return decode_expo_profile(raw, slot, self.expo_enabled_bits, self.expo_crc_ok)

    @property
    def profiles(self) -> list[Profile]:
        return self.list_profiles()

    def slot_status(self, slot: SlotId) -> str:
        """'occupied' | 'empty' | 'blocked'."""
        if is_xmp_slot_blocked_by_expo(slot, self.expo_present):
            return "blocked"
        return "occupied" if self.get_profile(slot) is not None else "empty"

    def available_empty_slots(self) -> list[SlotId]:
        return [s for s in ALL_SLOTS if self.slot_status(s) == "empty"]

    def _ensure_xmp_header(self) -> None:
        if self.xmp_header_present:
            return
        start = XMP_HEADER_OFFSET
        self.data[start : start + XMP_HEADER_SIZE] = bytes(XMP_HEADER_SIZE)
        self.data[start : start + 2] = XMP_MAGIC
        self.data[start + 2] = XMP_VERSION
        self._update_xmp_header_crc()

    def _ensure_expo_header(self) -> None:
        if self.expo_present:
            return
        start = EXPO_HEADER_OFFSET
        self.data[start : start + EXPO_HEADER_SIZE] = bytes(EXPO_HEADER_SIZE)
        self.data[start : start + 4] = EXPO_MAGIC
        self.data[start + 4] = EXPO_VERSION
        self.data[start + 5] = 0
        self._update_expo_crc()

    def _existing_expo_bits(self) -> int:
        bits = 0
        for slot in EXPO_SLOTS:
            off = slot_profile_offset(slot)
            raw = bytes(self.data[off : off + EXPO_PROFILE_SIZE])
            if any(raw):
                bits |= 1 << (slot.index - 1)
        return bits

    def _erase_xmp_slot(self, slot: SlotId) -> None:
        off = slot_profile_offset(slot)
        self.data[off : off + XMP_PROFILE_SIZE] = bytes(XMP_PROFILE_SIZE)
        if slot.index <= 3:
            self.data[XMP_ENABLED_BYTE] = int(self.data[XMP_ENABLED_BYTE]) & ~(1 << (slot.index - 1))
            self._write_xmp_name(slot.index, "")

    def _remove_xmp_profile(self, slot: SlotId) -> None:
        if self.get_profile(slot) is None:
            raise SlotError(f"Профиль {slot.label} отсутствует.")
        self._erase_xmp_slot(slot)
        self._update_xmp_header_crc()

    def _remove_expo_profile(self, slot: SlotId) -> None:
        if self.get_profile(slot) is None:
            raise SlotError(f"Профиль {slot.label} отсутствует.")
        off = slot_profile_offset(slot)
        self.data[off : off + EXPO_PROFILE_SIZE] = bytes(EXPO_PROFILE_SIZE)
        remaining_bits = self._existing_expo_bits()
        if remaining_bits == 0:
            start, end = EXPO_HEADER_AND_SLOTS
            self.data[start:end] = bytes(end - start)
        else:
            self.data[EXPO_ENABLED_BYTE] = remaining_bits
            self._update_expo_crc()

    def delete_profile(self, slot: SlotId) -> None:
        if self.get_profile(slot) is None:
            raise SlotError(f"Профиль {slot.label} отсутствует или недоступен.")
        if slot.fmt == "xmp":
            self._remove_xmp_profile(slot)
        else:
            self._remove_expo_profile(slot)

    def rename_profile(self, slot: SlotId, name: str) -> None:
        if slot.fmt != "xmp" or slot.index > 3:
            raise SlotError("Имя хранится в SPD только для XMP 1–3.")
        if self.get_profile(slot) is None:
            raise SlotError(f"Профиль {slot.label} отсутствует.")
        name = name.replace("\0", " ").strip()
        if not name:
            raise ValueError("Имя профиля не может быть пустым.")
        if not _is_ascii_printable(name):
            raise ValueError("Имя XMP: только печатная латиница/ASCII, не более 16 символов.")
        self._write_xmp_name(slot.index, name)
        self._update_xmp_header_crc()

    def set_enabled(self, slot: SlotId, enabled: bool) -> None:
        if self.get_profile(slot) is None:
            raise SlotError(f"Профиль {slot.label} отсутствует.")
        if slot.fmt == "xmp":
            if slot.index > 3:
                raise SlotError("XMP 4–5 включаются наличием профиля; используйте копирование или удаление.")
            if enabled:
                self.data[XMP_ENABLED_BYTE] = int(self.data[XMP_ENABLED_BYTE]) | (1 << (slot.index - 1))
            else:
                self.data[XMP_ENABLED_BYTE] = int(self.data[XMP_ENABLED_BYTE]) & ~(1 << (slot.index - 1))
            self._update_xmp_header_crc()
        else:
            if enabled:
                self.data[EXPO_ENABLED_BYTE] = self._existing_expo_bits() | (1 << (slot.index - 1))
            else:
                self.data[EXPO_ENABLED_BYTE] = self._existing_expo_bits() & ~(1 << (slot.index - 1))
            self._update_expo_crc()

    def write_profile(self, slot: SlotId, profile: Profile, allow_remove_conflicts: bool = False) -> list[SlotId]:
        """Записать профиль в слот, пересчитав нужные CRC.

        Возвращает список профилей, удалённых из-за несовместимости раскладки
        (XMP 3/4 при создании блока EXPO).
        """
        removed: list[SlotId] = []
        if is_xmp_slot_blocked_by_expo(slot, self.expo_present):
            raise SlotUnavailableError(
                f"{slot.label} пересекается с блоком EXPO. Освободите слот XMP 3/4 или удалите EXPO."
            )
        if slot.fmt == "expo" and not self.expo_present:
            conflicts = [
                s
                for s in (SlotId("xmp", 3), SlotId("xmp", 4))
                if self.get_profile(s) is not None
            ]
            if conflicts and not allow_remove_conflicts:
                labels = ", ".join(s.label for s in conflicts)
                raise SlotConflictError(
                    f"Создание блока EXPO перезапишет область {labels}. "
                    "Подтвердите удаление конфликтующих слотов или сначала перенесите их."
                )
            for s in conflicts:
                if self.get_profile(s) is not None:
                    self._erase_xmp_slot(s)
                    removed.append(s)
            if conflicts:
                self._update_xmp_header_crc()

        prof = profile.clone()
        prof.slot = slot
        if slot.fmt == "xmp":
            self._ensure_xmp_header()
            raw = prof.serialize()
            off = slot_profile_offset(slot)
            self.data[off : off + XMP_PROFILE_SIZE] = raw
            if slot.index <= 3:
                self._write_xmp_name(slot.index, prof.name)
                bit = 1 << (slot.index - 1)
                if prof.enabled:
                    self.data[XMP_ENABLED_BYTE] = int(self.data[XMP_ENABLED_BYTE]) | bit
                else:
                    self.data[XMP_ENABLED_BYTE] = int(self.data[XMP_ENABLED_BYTE]) & ~bit
            self._update_xmp_header_crc()
        else:
            self._ensure_expo_header()
            raw = prof.serialize()
            off = slot_profile_offset(slot)
            self.data[off : off + EXPO_PROFILE_SIZE] = raw
            self.data[EXPO_ENABLED_BYTE] = self._existing_expo_bits() | (1 << (slot.index - 1))
            self._update_expo_crc()
        return removed

    def recalc_profile(self, slot: SlotId, new_rate_mt: int, mode: str = MODE_PRESERVE_NS):
        profile = self.get_profile(slot)
        if profile is None:
            raise SlotError(f"Профиль {slot.label} отсутствует.")
        result = recalc_profile(profile, new_rate_mt, mode)
        if result.changed:
            self.write_profile(slot, result.profile)
        return result

    # -------------------------------------------------------------- базовый блок
    @property
    def base_tck_ps(self) -> int:
        return get_u16le(self.data, 20)

    @property
    def base_rate(self) -> int:
        return nominal_rate_from_tck(self.base_tck_ps)

    @property
    def base_crc_ok(self) -> bool:
        return get_u16le(self.data, 510) == crc16_xmodem(self.data[:510])

    @property
    def bytes_used(self) -> int:
        return int(self.data[0])

    @property
    def spd_revision(self) -> str:
        return f"{self.data[1] >> 4}.{self.data[1] & 0x0F}"

    @property
    def module_type_code(self) -> int:
        return int(self.data[3]) & 0x0F

    @property
    def module_type(self) -> str:
        return BASE_MODULE_TYPES.get(self.module_type_code, f"Тип {self.module_type_code}")

    @property
    def density_gb(self) -> int:
        idx = int(self.data[4]) & 0x0F
        return BASE_DENSITIES_GB[idx] if idx < len(BASE_DENSITIES_GB) else 0

    @property
    def device_width(self) -> int:
        return BASE_DEVICE_WIDTHS[(int(self.data[6]) >> 5) & 0x03]

    @property
    def bank_groups(self) -> int:
        return BASE_BANK_GROUPS[(int(self.data[7]) >> 5) & 0x03]

    @property
    def banks_per_group(self) -> int:
        return BASE_BANKS_PER_GROUP[min(2, int(self.data[7]) & 0x07)]

    @property
    def row_addresses(self) -> int:
        return BASE_ROW_ADDRESSES[(int(self.data[5]) & 0x1F) % 3]

    @property
    def column_addresses(self) -> int:
        return BASE_COLUMN_ADDRESSES[(int(self.data[5]) >> 5) & 0x01]

    @property
    def part_number(self) -> str:
        return _decode_ascii(bytes(self.data[521:551]))

    @property
    def module_manufacturer_id(self) -> str:
        return bytes(self.data[512:514]).hex().upper()

    @property
    def dram_manufacturer_id(self) -> str:
        return bytes(self.data[552:554]).hex().upper()

    def set_module_manufacturer_id(self, value: str) -> str:
        """Записать SPD · module vendor ID (2 байта 512–513, 4 hex-цифры) и обновить CRC JEDEC."""
        canonical, raw = _parse_hex2(value, "SPD · module vendor ID")
        self.data[512:514] = raw
        self._update_base_crc()
        return canonical

    def set_dram_manufacturer_id(self, value: str) -> str:
        """Записать DRAM manufacturer ID (2 байта 552–553, 4 hex-цифры) и обновить CRC JEDEC."""
        canonical, raw = _parse_hex2(value, "DRAM manufacturer ID")
        self.data[552:554] = raw
        self._update_base_crc()
        return canonical

    @property
    def serial_number(self) -> str:
        """Серийный номер: 4 байта 517..520, старший байт первым, 8 hex-цифр."""
        return bytes(self.data[517:521]).hex().upper()

    def set_serial_number(self, value: str) -> str:
        """Записать серийный номер (8 hex-цифр, можно с префиксом 0x) и обновить CRC JEDEC."""
        text = str(value).strip().replace(" ", "").replace("\t", "")
        if text.lower().startswith("0x"):
            text = text[2:]
        if len(text) != 8 or any(ch not in "0123456789abcdefABCDEF" for ch in text):
            raise ValueError("Серийный номер: нужно ровно 8 шестнадцатеричных цифр (0–9, A–F), например 0104EEF6.")
        raw = bytes.fromhex(text)
        self.data[517:521] = raw
        self._update_base_crc()
        return raw.hex().upper()

    def set_part_number(self, value: str) -> str:
        """Записать Part Number модуля (ASCII, до 30 символов) и обновить CRC JEDEC.

        Поле занимает байты 521..550; строка дополняется нулевыми байтами.
        Не-ASCII символы отклоняются, чтобы не портить поле кодировкой.
        """
        text = str(value).strip()
        if len(text) > 30:
            raise ValueError("Part Number: не более 30 символов ASCII.")
        if any(not (0x20 <= ord(ch) <= 0x7E) for ch in text):
            raise ValueError("Part Number: допустима только печатная латиница/ASCII (пробел и символы 0x20–0x7E).")
        encoded = text.encode("ascii")
        self.data[521:551] = encoded.ljust(30, b"\0")
        self._update_base_crc()
        return text

    @property
    def manufacture_year(self) -> int | None:
        b = int(self.data[515])
        try:
            return 2000 + int(f"{b:02X}")
        except ValueError:
            return None

    @property
    def manufacture_week(self) -> int | None:
        b = int(self.data[516])
        try:
            week = int(f"{b:02X}")
            return week if 1 <= week <= 53 else None
        except ValueError:
            return None

    @property
    def manufacture_date(self) -> str:
        year, week = self.manufacture_year, self.manufacture_week
        if year is None:
            return "—"
        return f"{year}" + (f", неделя {week:02d}" if week else "")

    def set_manufacture_date(self, year: int, week: int) -> str:
        """Записать дату выпуска (год 2000–2099, неделя 1–53) в байты 515–516 в BCD и обновить CRC JEDEC."""
        try:
            year_i, week_i = int(year), int(week)
        except (TypeError, ValueError) as exc:
            raise ValueError("Дата выпуска: год и неделя должны быть целыми числами.") from exc
        if not 2000 <= year_i <= 2099:
            raise ValueError("Дата выпуска: год должен быть в диапазоне 2000–2099.")
        if not 1 <= week_i <= 53:
            raise ValueError("Дата выпуска: неделя должна быть в диапазоне 1–53.")
        yy = year_i - 2000
        self.data[515] = ((yy // 10) << 4) | (yy % 10)
        self.data[516] = ((week_i // 10) << 4) | (week_i % 10)
        self._update_base_crc()
        return self.manufacture_date

    def base_timings(self) -> dict[str, int]:
        return {s.key: get_u16le(self.data, s.offset) for s in BASE_TIMING_SPECS}

    def base_timing_info(self) -> list[dict[str, int | str | float]]:
        """Строки для таблицы базовых таймингов."""
        tck = self.base_tck_ps
        rows: list[dict[str, int | str | float]] = []
        for spec in BASE_TIMING_SPECS:
            raw = get_u16le(self.data, spec.offset)
            ticks = time_to_ticks(raw * spec.scale, tck) if tck else 0
            rows.append(
                {
                    "key": spec.key,
                    "label": spec.label,
                    "offset": spec.offset,
                    "unit": spec.unit,
                    "raw": raw,
                    "ticks": ticks,
                    "group": spec.group,
                    "hint": spec.hint,
                }
            )
        return rows

    def set_base_timing(self, key: str, value: int) -> None:
        spec = BASE_TIMING_BY_KEY.get(key)
        if spec is None:
            raise KeyError(key)
        value = int(value)
        if not 0 <= value <= 0xFFFF:
            raise ValueError("Значение JEDEC-тайминга должно быть в диапазоне 0..65535.")
        put_u16le(self.data, spec.offset, value)
        self._update_base_crc()

    def set_base_rate(self, new_rate_mt: int, recalc: bool = True, mode: str = MODE_PRESERVE_NS) -> int:
        """Изменить tCK базового блока и, при необходимости, пересчитать его тайминги."""
        new_rate = int(new_rate_mt)
        if not 2000 <= new_rate <= 12000:
            raise ValueError("Частота JEDEC вне диапазона 2000..12000 MT/s.")
        if mode not in RECALC_MODES:
            raise ValueError(f"Неизвестный режим пересчёта: {mode}")
        old_tck = self.base_tck_ps
        new_tck = tck_from_rate(new_rate)
        if recalc and old_tck and new_tck != old_tck:
            if mode != MODE_PRESERVE_NS:
                for spec in BASE_TIMING_SPECS:
                    raw = get_u16le(self.data, spec.offset)
                    if raw <= 0:
                        continue
                    ticks = time_to_ticks(raw * spec.scale, old_tck)
                    put_u16le(self.data, spec.offset, ticks_to_raw_unit(ticks, new_tck, spec.unit))
        put_u16le(self.data, 20, new_tck)
        self._update_base_crc()
        return new_tck

    # -------------------------------------------------------------- диагностика
    def validate(self) -> list[Issue]:
        issues: list[Issue] = []
        if not self.base_crc_ok:
            issues.append(Issue("error", "base.crc", "Контрольная сумма базового блока SPD не совпадает.", "JEDEC"))
        if self.bytes_used < 0x30:
            issues.append(Issue("warning", "base.bytes_used", f"Bytes Used = 0x{self.bytes_used:02X} (< 0x30).", "JEDEC"))
        if self.module_type_code not in BASE_MODULE_TYPES:
            issues.append(Issue("warning", "base.form_factor", "Неизвестный код форм-фактора модуля.", "JEDEC"))
        if self.base_tck_ps <= 0:
            issues.append(Issue("error", "base.tck", "tCK базового блока равен нулю.", "JEDEC"))
        else:
            base_ticks = time_to_ticks(get_u16le(self.data, 30), self.base_tck_ps)
            if not 20 <= base_ticks <= 98:
                issues.append(Issue("warning", "base.cl", f"Базовый CL={base_ticks} вне обычного диапазона 20..98.", "JEDEC"))
            t_rc = get_u16le(self.data, 38)
            t_ras = get_u16le(self.data, 36)
            t_rp = get_u16le(self.data, 34)
            if t_rc and t_ras and t_rp and t_rc + 10 < t_ras + t_rp:
                issues.append(Issue("warning", "base.rc", "Базовый tRC меньше tRAS + tRP.", "JEDEC"))
            for key in ("tRFC1_slr", "tRFC2_slr", "tRFCsb_slr"):
                val = get_u16le(self.data, BASE_TIMING_BY_KEY[key].offset)
                if val and not 30 <= val <= 1200:
                    issues.append(Issue("warning", "base.rfc", f"Базовый {key} = {val} нс выглядит необычно.", "JEDEC"))

        if self.xmp_header_present:
            if self.xmp_version != XMP_VERSION:
                issues.append(Issue("warning", "xmp.version", f"Версия XMP 0x{self.xmp_version:02X} (ожидается 0x30).", "XMP"))
            if not self.xmp_header_crc_ok:
                issues.append(Issue("error", "xmp.header_crc", "CRC заголовка XMP не совпадает.", "XMP"))
            stray = self.xmp_enabled_bits & ~0x07
            if stray:
                issues.append(Issue("info", "xmp.enabled_bits", "В байте включения XMP установлены нестандартные биты.", "XMP"))
        for slot in XMP_SLOTS:
            if not self.xmp_header_present or is_xmp_slot_blocked_by_expo(slot, self.expo_present):
                continue
            prof = self.get_profile(slot)
            if prof is not None:
                issues.extend(validate_profile(prof))
                if slot.index <= 3 and self.xmp_header_present and not self.xmp_header_crc_ok:
                    pass
        if self.xmp_header_present:
            for slot in XMP_SLOTS[:3]:
                if self.get_profile(slot) is None and (self.xmp_enabled_bits & (1 << (slot.index - 1))):
                    issues.append(Issue("warning", "xmp.empty_enabled", f"XMP {slot.index} включён, но данные профиля пусты.", "XMP"))
        elif any(any(self.data[s_profile_offset(s) : s_profile_offset(s) + 64]) for s in XMP_SLOTS[:3]):
            issues.append(Issue("warning", "xmp.header_missing", "Найдены данные профилей XMP, но заголовок XMP отсутствует.", "XMP"))

        if self.expo_present:
            if self.expo_version != EXPO_VERSION:
                issues.append(Issue("warning", "expo.version", f"Версия EXPO 0x{self.expo_version:02X} (ожидается 0x10).", "EXPO"))
            if not self.expo_crc_ok:
                issues.append(Issue("error", "expo.crc", "CRC блока EXPO не совпадает.", "EXPO"))
            for slot in EXPO_SLOTS:
                prof = self.get_profile(slot)
                if prof is not None:
                    issues.extend(validate_profile(prof))
                elif self.expo_enabled_bits & (1 << (slot.index - 1)):
                    issues.append(
                        Issue("warning", "expo.empty_enabled", f"EXPO {slot.index} включён в заголовке, но его область пуста.", "EXPO")
                    )
        return issues

    def issue_counts(self, issues: list[Issue] | None = None) -> dict[str, int]:
        issues = self.validate() if issues is None else issues
        counts = {"error": 0, "warning": 0, "info": 0}
        for issue in issues:
            counts[issue.level] = counts.get(issue.level, 0) + 1
        return counts

    # ------------------------------------------------------------------ запись
    def save(
        self,
        path: str | Path | None = None,
        backup_dir: str | Path | None = None,
        make_backup: bool = True,
    ) -> tuple[Path, Path | None]:
        """Атомарно сохранить образ. При перезаписи существующего файла — резервная копия.

        Возвращает (новый_путь, путь_резервной_копии_или_None).
        """
        target = Path(path) if path is not None else self.path
        if target is None:
            raise SpdError("Не указан путь сохранения.")
        target = target.expanduser().resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        backup_path: Path | None = None
        if target.exists() and make_backup:
            backup_root = (
                Path(backup_dir).expanduser().resolve()
                if backup_dir
                else _default_backup_root()
            )
            backup_root.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
            backup_path = backup_root / f"{target.stem}.{stamp}{target.suffix}.bak"
            backup_path.write_bytes(target.read_bytes())
        self.recalc_all_crcs()
        fd, tmp_name = tempfile.mkstemp(prefix=".ddr5studio-", suffix=".tmp", dir=str(target.parent))
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(self.data)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_name, target)
        finally:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
        self.path = target
        return target, backup_path


def _default_backup_root() -> Path:
    """Резервные копии: рядом с EXE (или системный fallback для исходников)."""
    from .library import default_backup_dir

    return default_backup_dir()


# ------------------------------------------------------------------ переводы
def plan_transfer(
    source_doc: SpdFile,
    source_slot: SlotId,
    dest_doc: SpdFile,
    dest_slot: SlotId,
    move: bool = False,
) -> TransferPreview:
    """Проверить перевод профиля и вернуть предупреждения для диалога."""
    src = source_doc.get_profile(source_slot)
    if src is None:
        raise SlotError(f"Исходный профиль {source_slot.label} отсутствует.")
    if dest_doc is source_doc and dest_slot == source_slot:
        raise SlotError("Источник и назначение совпадают.")
    if is_xmp_slot_blocked_by_expo(dest_slot, dest_doc.expo_present):
        raise SlotUnavailableError(
            f"{dest_slot.label} в файле «{dest_doc.file_name}» пересекается с блоком EXPO и недоступен."
        )
    conflicts: list[str] = []
    if dest_slot.fmt == "expo" and not dest_doc.expo_present:
        for s in (SlotId("xmp", 3), SlotId("xmp", 4)):
            p = dest_doc.get_profile(s)
            if p is not None and not (move and dest_doc is source_doc and s == source_slot):
                conflicts.append(s.label)
            elif p is not None:
                conflicts.append(s.label)
    existing = dest_doc.get_profile(dest_slot)
    converted = src.fmt != dest_slot.fmt
    warnings: list[str] = []
    if conflicts:
        warnings.append(
            "Для создания блока EXPO будут удалены пересекающиеся профили: " + ", ".join(conflicts) + "."
        )
    if converted:
        if dest_slot.fmt == "expo":
            warnings.append(
                "Конвертация XMP → EXPO: общие тайминги и напряжения сохранятся. "
                "Маска CL, Command Rate, XMP lower limits и флаги XMP не переносятся."
            )
        else:
            warnings.append(
                "Конвертация EXPO → XMP: CL будет вычислен из tAA/tCK, Command Rate = 2N, "
                "маска поддерживаемых CL создастся автоматически."
            )
    if move:
        warnings.append("Операция «Перенести»: исходный профиль будет удалён после успешной записи.")
    else:
        warnings.append("Операция «Копировать»: исходный профиль останется без изменений.")
    return TransferPreview(
        source_doc=source_doc,
        source_slot=source_slot,
        dest_doc=dest_doc,
        dest_slot=dest_slot,
        move=move,
        converted=converted,
        source_name=src.display_name,
        replaced_name=existing.display_name if existing is not None else None,
        removed=conflicts,
        warnings=warnings,
    )


def transfer_profile(
    source_doc: SpdFile,
    source_slot: SlotId,
    dest_doc: SpdFile,
    dest_slot: SlotId,
    move: bool = False,
) -> TransferResult:
    """Копировать/перенести профиль (в том числе с конвертацией XMP ↔ EXPO).

    Операция транзакционна: при любой ошибке оба документа возвращаются к
    исходным байтам. Путь файла и признак сохранения не меняются.
    """
    src = source_doc.get_profile(source_slot)
    if src is None:
        raise SlotError(f"Исходный профиль {source_slot.label} отсутствует.")
    preview = plan_transfer(source_doc, source_slot, dest_doc, dest_slot, move)
    snapshots: list[tuple[SpdFile, bytes]] = [(source_doc, source_doc.snapshot())]
    if dest_doc is not source_doc:
        snapshots.append((dest_doc, dest_doc.snapshot()))
    try:
        dest_profile = convert_profile(src, dest_slot)
        dest_profile = rename_for_new_slot(dest_profile, dest_slot, src.display_name)
        if dest_profile.fmt == "xmp":
            dest_profile.enabled = True
        removed_slots = dest_doc.write_profile(dest_slot, dest_profile, allow_remove_conflicts=True)
        if move and source_doc.get_profile(source_slot) is not None:
            source_doc.delete_profile(source_slot)
        source_cleared = move and source_doc.get_profile(source_slot) is None
        verb = "Перенесён" if move else "Скопирован"
        conv_text = " с конвертацией" if preview.converted else ""
        message = f"{verb}{conv_text}: {source_slot.label} → {dest_slot.label} · {dest_doc.file_name}"
        return TransferResult(
            source_slot=source_slot,
            dest_slot=dest_slot,
            dest_path=dest_doc.path,
            converted=preview.converted,
            moved=move,
            source_cleared=source_cleared,
            replaced_name=preview.replaced_name,
            removed=[s.label for s in removed_slots],
            message=message,
        )
    except Exception:
        for doc, snap in snapshots:
            doc.restore(snap)
        raise


# ---------------------------------------------------------------------------
# Kingbank / AGESA: 24Gb и 48Gb «non-binary» микросхемы
# ---------------------------------------------------------------------------
KINGBANK_TRFC_NS = {"tRFC1": 410, "tRFC2": 220, "tRFCsb": 190}
_KINGBANK_BASE_TRFC = (
    ("tRFC1_slr", "tRFC1"),
    ("tRFC2_slr", "tRFC2"),
    ("tRFCsb_slr", "tRFCsb"),
    ("tRFC1_dlr", "tRFC1"),
    ("tRFC2_dlr", "tRFC2"),
    ("tRFCsb_dlr", "tRFCsb"),
)


@dataclass(frozen=True)
class TrfcChange:
    scope: str
    slot_key: str | None
    field: str
    old_ns: int
    new_ns: int


@dataclass
class KingbankAnalysis:
    density_gb: int
    is_non_binary: bool
    affected: bool
    changes: list[TrfcChange] = field(default_factory=list)
    recommended: dict[str, int] = field(default_factory=lambda: dict(KINGBANK_TRFC_NS))

    @property
    def profile_scopes(self) -> list[str]:
        seen: list[str] = []
        for ch in self.changes:
            if ch.scope not in seen:
                seen.append(ch.scope)
        return seen

    def summary(self) -> str:
        if not self.is_non_binary:
            return (
                f"Микросхемы {self.density_gb} Гбит не относятся к «non-binary» 24/48 Гбит — "
                "исправление Kingbank/AGESA не требуется."
            )
        if not self.affected:
            return (
                f"Модуль 24/48 Гбит ({self.density_gb} Гбит): значения tRFC уже не ниже рекомендуемых "
                "410/220/190 нс — исправление не требуется."
            )
        scopes = self.profile_scopes
        return (
            f"Обнаружены заниженные tRFC для 24/48 Гбит: {len(self.changes)} значений в "
            + ", ".join(scopes)
            + ". Рекомендуется 410/220/190 нс."
        )


@dataclass
class KingbankFixResult:
    applied: bool
    density_gb: int
    is_non_binary: bool
    changes: list[TrfcChange] = field(default_factory=list)
    message: str = ""


def analyze_kingbank_agesa(self: SpdFile) -> KingbankAnalysis:
    """Найти заниженные tRFC у 24/48-Гбит («non-binary») модулей.

    Проблема совместимости с новыми AGESA (Mixed Refresh Mode): Kingbank
    записывает в tRFC2/tRFCsb значения для 16-Гбит чипов (295/160/130 нс),
    тогда как для 24-Гбит (и 48-Гбит) JEDEC-ориентир — 410/220/190 нс.
    """
    density = self.density_gb
    non_binary = density in (24, 48)
    changes: list[TrfcChange] = []
    if non_binary:
        base = self.base_timings()
        for base_key, timing_key in _KINGBANK_BASE_TRFC:
            old = int(base.get(base_key, 0))
            rec = KINGBANK_TRFC_NS[timing_key]
            if 0 < old < rec:
                changes.append(TrfcChange("JEDEC", None, base_key, old, rec))
        for prof in self.list_profiles():
            for timing_key in ("tRFC1", "tRFC2", "tRFCsb"):
                old = int(prof.timings.get(timing_key, 0))
                rec = KINGBANK_TRFC_NS[timing_key]
                if 0 < old < rec:
                    changes.append(TrfcChange(prof.slot.label, prof.slot.key, timing_key, old, rec))
    return KingbankAnalysis(density, non_binary, bool(changes), changes)


def fix_kingbank_agesa(self: SpdFile) -> KingbankFixResult:
    """Поднять заниженные tRFC в JEDEC и во всех XMP/EXPO-профилях до 410/220/190 нс.

    Остальные тайминги, напряжения, имена и флаги не меняются. Все CRC
    пересчитываются; при ошибке образ возвращается к исходному состоянию.
    """
    analysis = analyze_kingbank_agesa(self)
    if not analysis.affected:
        return KingbankFixResult(False, analysis.density_gb, analysis.is_non_binary, [], analysis.summary())
    before = self.snapshot()
    try:
        for ch in analysis.changes:
            if ch.slot_key is None:
                put_u16le(self.data, BASE_TIMING_BY_KEY[ch.field].offset, ch.new_ns)
        touched_slots: list[SlotId] = []
        for ch in analysis.changes:
            if ch.slot_key is not None:
                slot = next((s for s in ALL_SLOTS if s.key == ch.slot_key), None)
                if slot is not None and slot not in touched_slots:
                    touched_slots.append(slot)
        for slot in touched_slots:
            prof = self.get_profile(slot)
            if prof is None:
                continue
            for ch in analysis.changes:
                if ch.slot_key == slot.key:
                    prof.timings[ch.field] = ch.new_ns
            self.write_profile(slot, prof)
        self._update_base_crc()
        self.recalc_all_crcs()
        after = analyze_kingbank_agesa(self)
        if after.affected:
            raise SpdError("Не удалось исправить все заниженные значения tRFC.")
    except Exception:
        self.restore(before)
        raise
    scopes = analysis.profile_scopes
    return KingbankFixResult(
        True,
        analysis.density_gb,
        True,
        list(analysis.changes),
        f"Kingbank/AGESA fix: обновлено {len(analysis.changes)} значений tRFC ({', '.join(scopes)}) до 410/220/190 нс.",
    )


SpdFile.analyze_kingbank_agesa = analyze_kingbank_agesa  # type: ignore[attr-defined]
SpdFile.fix_kingbank_agesa = fix_kingbank_agesa  # type: ignore[attr-defined]
