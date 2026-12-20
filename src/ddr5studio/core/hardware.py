"""Обмен с планкой SPD по I2C через Arduino и прошивку SPD-Reader-Writer.

Протокол совместим с открытой прошивкой 1a2m3/SPD-Reader-Writer (GPL-3.0):
пакет ответа — ``&``, длина, тело, контрольная сумма (сумма байтов по модулю 256).
Порт работает на 115200 бод, DTR/RTS включены.

Модуль не зависит от Qt и может тестироваться с поддельным serial-бэкендом.
"""
from __future__ import annotations

import shutil
import time
from dataclasses import dataclass
from datetime import datetime
from importlib.util import find_spec
from pathlib import Path
from typing import Callable, Protocol

SPD_SIZE = 1024
PAGE_SIZE = 16
READ_CHUNK = 32

# Значения команда из Arduino.cs (enum Command).
CMD_GET = 0xFF
CMD_ENABLE = 1
CMD_READ_BYTE = 2
CMD_WRITE_BYTE = 3
CMD_WRITE_PAGE = 4
CMD_WRITE_TEST = 5
CMD_DDR4_DETECT = 6
CMD_DDR5_DETECT = 7
CMD_SPD5_HUB_REG = 8
CMD_SIZE = 9
CMD_SCAN_BUS = 10
CMD_BUS_CLOCK = 11
CMD_PROBE_ADDRESS = 12
CMD_PIN_CONTROL = 13
CMD_PIN_RESET = 14
CMD_RSWP = 15
CMD_PSWP = 16
CMD_RSWP_REPORT = 17
CMD_VERSION = 18
CMD_TEST = 19
CMD_NAME = 20
CMD_FACTORY_RESET = 21

SIZE_TABLE = {0: 0, 1: 256, 2: 512, 3: 1024}
RSWP_DDR5_BLOCKS = 16
RSWP_SUPPORT_DDR5 = 1 << 5


class HardwareError(RuntimeError):
    """Ошибка обмена с Arduino/SPD."""


class HardwareUnavailable(HardwareError):
    """Не установлен pyserial или не найден COM-порт."""


@dataclass(frozen=True)
class SerialPortInfo:
    device: str
    description: str = ""
    hwid: str = ""


@dataclass
class DeviceInfo:
    address: int
    is_ddr5: bool
    is_ddr4: bool
    size: int
    probed: bool = True


@dataclass
class WriteReport:
    backup: bytes
    changed_bytes: int
    bytes_written: int
    pages_written: int
    verified: bool


ProgressCallback = Callable[[int, int], None]


def serial_available() -> bool:
    return find_spec("serial") is not None


def _list_ports_module():
    try:
        from serial.tools import list_ports  # type: ignore
    except Exception as exc:  # pragma: no cover - зависит от окружения
        raise HardwareUnavailable("Не установлен pyserial (нет модуля serial).") from exc
    return list_ports


def list_serial_ports() -> list[SerialPortInfo]:
    """Список доступных COM-портов (без открытия портов)."""
    lp = _list_ports_module()
    result: list[SerialPortInfo] = []
    for p in lp.comports():
        result.append(SerialPortInfo(str(p.device), str(getattr(p, "description", "") or ""), str(getattr(p, "hwid", "") or "")))
    result.sort(key=lambda x: x.device)
    return result


class HardwareBackend(Protocol):
    def write(self, data: bytes) -> None: ...
    def read_exact(self, count: int, timeout: float) -> bytes: ...
    def reset_input_buffer(self) -> None: ...
    def reset_output_buffer(self) -> None: ...
    def close(self) -> None: ...


class SerialBackend:
    """serial-порт Windows через pyserial (DTR/RTS как в SPD-Reader-Writer)."""

    def __init__(self, port: str, baudrate: int = 115200) -> None:
        try:
            import serial  # type: ignore
        except Exception as exc:  # pragma: no cover
            raise HardwareUnavailable("Не установлен pyserial (нет модуля serial).") from exc
        try:
            self._serial = serial.Serial(
                port=port,
                baudrate=int(baudrate),
                timeout=0.05,
                write_timeout=1.0,
                xonxoff=False,
                rtscts=False,
                dsrdtr=False,
            )
            self._serial.dtr = True
            self._serial.rts = True
        except Exception as exc:
            raise HardwareError(f"Не удалось открыть порт {port}: {exc}") from exc

    def write(self, data: bytes) -> None:
        try:
            self._serial.write(data)
            self._serial.flush()
        except Exception as exc:
            raise HardwareError(f"Ошибка записи в порт: {exc}") from exc

    def read_exact(self, count: int, timeout: float) -> bytes:
        deadline = time.monotonic() + max(0.01, timeout)
        buf = bytearray()
        while len(buf) < count:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise HardwareError("Таймаут ответа Arduino.")
            try:
                chunk = self._serial.read(count - len(buf))
            except Exception as exc:
                raise HardwareError(f"Ошибка чтения порта: {exc}") from exc
            if chunk:
                buf.extend(chunk)
            elif time.monotonic() >= deadline:
                break
        if len(buf) != count:
            raise HardwareError("Arduino не прислал полный ответ (таймаут).")
        return bytes(buf)

    def reset_input_buffer(self) -> None:
        try:
            self._serial.reset_input_buffer()
        except Exception:
            pass

    def reset_output_buffer(self) -> None:
        try:
            self._serial.reset_output_buffer()
        except Exception:
            pass

    def wait_boot(self, seconds: float = 1.3) -> None:
        """Arduino перезагружается от DTR при открытии порта; ждём загрузчик и чистим вход."""
        time.sleep(max(0.0, float(seconds)))
        try:
            self._serial.reset_input_buffer()
        except Exception:
            pass

    def close(self) -> None:
        try:
            if self._serial is not None and self._serial.is_open:
                self._serial.close()
        except Exception:
            pass


class ArduinoClient:
    """Клиент протокола прошивки SpdReaderWriter.ino."""

    def __init__(self, backend: HardwareBackend, timeout: float = 3.0) -> None:
        self.backend = backend
        self.timeout = float(timeout)

    def _execute(self, payload: list[int] | bytes, timeout: float | None = None) -> bytes:
        data = bytes(payload)
        if not data:
            raise HardwareError("Пустая команда Arduino.")
        limit = self.timeout if timeout is None else float(timeout)
        deadline = time.monotonic() + limit
        try:
            self.backend.reset_input_buffer()
            self.backend.reset_output_buffer()
            self.backend.write(data)
            while True:
                b = self.backend.read_exact(1, max(0.05, deadline - time.monotonic()))
                if b == b"@":  # асинхронное уведомление прошивки (например, SCAN)
                    self.backend.read_exact(1, max(0.05, deadline - time.monotonic()))
                    continue
                if b == b"&":
                    break
                # Мусор после открытия порта/загрузки Arduino пропускаем до таймаута.
                if time.monotonic() >= deadline:
                    raise HardwareError("Некорректный ответ Arduino (нет заголовка &).")
            length = self.backend.read_exact(1, max(0.05, deadline - time.monotonic()))[0]
            rest = self.backend.read_exact(length + 1, max(0.05, deadline - time.monotonic()))
        except HardwareError:
            raise
        except Exception as exc:
            raise HardwareError(f"Ошибка обмена с Arduino: {exc}") from exc
        body, checksum = rest[:length], rest[length]
        if (sum(body) & 0xFF) != checksum:
            raise HardwareError("Контрольная сумма ответа Arduino не совпадает.")
        return body

    @staticmethod
    def _flag(body: bytes) -> bool:
        return bool(body and body[0])

    def test(self, timeout: float | None = None) -> bool:
        return self._flag(self._execute([CMD_TEST], timeout))

    def version(self) -> int:
        body = self._execute([CMD_VERSION])
        if len(body) < 4:
            raise HardwareError("Прошивка Arduino вернула некорректную версию.")
        return int.from_bytes(body[:4], "little")

    def scan(self) -> list[int]:
        body = self._execute([CMD_SCAN_BUS])
        mask = body[0] if body else 0
        found = [0x50 + i for i in range(8) if mask & (1 << i)]
        if not found:
            # Некоторые связки/старые прошивки возвращают пустой bitmask,
            # хотя устройство отвечает. Поэтому дополнительно пробуем адреса.
            found = [a for a in range(0x50, 0x58) if self.probe(a)]
        return found

    def probe(self, address: int) -> bool:
        return self._flag(self._execute([CMD_PROBE_ADDRESS, int(address) & 0xFF]))

    def detect_ddr4(self, address: int) -> bool:
        return self._flag(self._execute([CMD_DDR4_DETECT, int(address) & 0xFF]))

    def detect_ddr5(self, address: int) -> bool:
        return self._flag(self._execute([CMD_DDR5_DETECT, int(address) & 0xFF]))

    def size(self, address: int) -> int:
        body = self._execute([CMD_SIZE, int(address) & 0xFF])
        return SIZE_TABLE.get(body[0] if body else 0, 0)

    def write_test(self, address: int, offset: int) -> bool:
        return self._flag(self._execute([CMD_WRITE_TEST, int(address) & 0xFF, (offset >> 8) & 0xFF, offset & 0xFF]))

    def rswp_report(self) -> int:
        body = self._execute([CMD_RSWP_REPORT])
        return body[0] if body else 0

    def rswp_get(self, address: int, block: int) -> bool:
        return self._flag(self._execute([CMD_RSWP, int(address) & 0xFF, int(block) & 0xFF, CMD_GET]))

    def rswp_set(self, address: int, block: int) -> bool:
        return self._flag(self._execute([CMD_RSWP, int(address) & 0xFF, int(block) & 0xFF, CMD_ENABLE]))

    def rswp_clear(self, address: int) -> bool:
        return self._flag(self._execute([CMD_RSWP, int(address) & 0xFF, 0, 0]))

    def pswp_get(self, address: int) -> bool:
        value = self._flag(self._execute([CMD_PSWP, int(address) & 0xFF, CMD_GET]))
        # Прошивка возвращает true, когда PSWP НЕ установлена (см. getPswp).
        return not value

    def pswp_set(self, address: int) -> bool:
        return self._flag(self._execute([CMD_PSWP, int(address) & 0xFF, CMD_ENABLE]))

    def read(self, address: int, offset: int, count: int) -> bytes:
        if not (0 < count <= 32):
            raise HardwareError("Чтение за один запрос: от 1 до 32 байт.")
        body = self._execute([CMD_READ_BYTE, int(address) & 0xFF, (offset >> 8) & 0xFF, offset & 0xFF, count])
        if len(body) != count:
            raise HardwareError(f"Arduino вернул {len(body)} байт вместо {count} (смещение 0x{offset:04X}).")
        return body

    def write_page(self, address: int, offset: int, data: bytes) -> bool:
        if not (0 < len(data) <= PAGE_SIZE) or offset % PAGE_SIZE + len(data) > PAGE_SIZE:
            raise HardwareError("Запись страницы: 1–16 байт без пересечения границы 16-байтной страницы.")
        payload = [CMD_WRITE_PAGE, int(address) & 0xFF, (offset >> 8) & 0xFF, offset & 0xFF, len(data), *data]
        return self._flag(self._execute(payload))

    def close(self) -> None:
        self.backend.close()


class HardwareSession:
    """Высокоуровневые операции: идентификация, чтение, запись, RSWP."""

    def __init__(self, client: ArduinoClient) -> None:
        self.client = client

    def scan(self) -> list[int]:
        return self.client.scan()

    def identify(self, address: int) -> DeviceInfo:
        probed = self.client.probe(address)
        if not probed:
            return DeviceInfo(address, False, False, 0, probed=False)
        is_ddr5 = self.client.detect_ddr5(address)
        is_ddr4 = False if is_ddr5 else self.client.detect_ddr4(address)
        if not (is_ddr5 or is_ddr4):
            # Как в SPD-Reader-Writer: если аппаратное определение DDR5 не
            # сработало, проверяем байт типа SPD (offset 0x02).
            try:
                code = self.client.read(address, 2, 1)[0]
                if code == 0x12:
                    is_ddr5 = True
                elif 0x0C <= code <= 0x11:
                    is_ddr4 = True
            except HardwareError:
                pass
        size = self.client.size(address) if (is_ddr5 or is_ddr4) else 0
        if is_ddr5 and not size:
            size = SPD_SIZE
        elif is_ddr4 and not size:
            size = 512
        return DeviceInfo(address, is_ddr5, is_ddr4, size, probed=True)

    def read_spd(self, address: int, size: int = SPD_SIZE, progress: ProgressCallback | None = None) -> bytes:
        if size <= 0:
            raise HardwareError("Размер SPD не определён.")
        if progress:
            progress(0, size)
        result = bytearray()
        for offset in range(0, size, READ_CHUNK):
            count = min(READ_CHUNK, size - offset)
            result.extend(self.client.read(address, offset, count))
            if progress:
                progress(len(result), size)
        return bytes(result)

    def rswp_status(self, address: int) -> list[bool]:
        return [self.client.rswp_get(address, b) for b in range(RSWP_DDR5_BLOCKS)]

    def write_spd(
        self,
        address: int,
        desired: bytes,
        *,
        current: bytes | None = None,
        progress: ProgressCallback | None = None,
    ) -> WriteReport:
        """Записать отличающиеся 16-байтные страницы DDR5 SPD и проверить результат.

        ``current`` можно передать, если вызывающий код уже прочитал планку для
        резервной копии. Без него планка читается повторно.
        """
        if len(desired) != SPD_SIZE:
            raise HardwareError(f"Для DDR5 SPD нужен образ {SPD_SIZE} байт, получено {len(desired)}.")
        if desired[2] != 0x12:
            raise HardwareError("В образе не DDR5 SPD (байт типа памяти не 0x12).")
        info = self.identify(address)
        if not info.is_ddr5:
            raise HardwareError(f"По адресу 0x{address:02X} не обнаружен DDR5 SPD.")
        if len(current or b"") != SPD_SIZE:
            current = self.read_spd(address, SPD_SIZE)
        assert current is not None
        changed_bytes = sum(1 for a, b in zip(current, desired) if a != b)
        if changed_bytes == 0:
            if progress:
                progress(SPD_SIZE, SPD_SIZE)
            return WriteReport(current, 0, 0, 0, True)
        pages_written = 0
        bytes_written = 0
        if progress:
            progress(0, SPD_SIZE)
        for offset in range(0, SPD_SIZE, PAGE_SIZE):
            want = desired[offset : offset + PAGE_SIZE]
            if current[offset : offset + PAGE_SIZE] == want:
                continue
            if not self.client.write_page(address, offset, want):
                raise HardwareError(
                    f"Не удалось записать страницу 0x{offset:03X}. "
                    "Возможна аппаратная защита RSWP или плохой контакт; уже записанные страницы могли измениться."
                )
            pages_written += 1
            bytes_written += PAGE_SIZE
            if progress:
                progress(offset + PAGE_SIZE, SPD_SIZE)
        verify = self.read_spd(address, SPD_SIZE)
        return WriteReport(current, changed_bytes, bytes_written, pages_written, verify == desired)


def save_hardware_backup(backup_root: str | Path, address: int, data: bytes) -> Path:
    """Сохранить снятый с планки дамп перед записью."""
    folder = Path(backup_root)
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    path = folder / f"spd_0x{address:02X}_{stamp}.spd.bak"
    path.write_bytes(data)
    return path


def firmware_dir() -> Path:
    return Path(__file__).resolve().parents[1] / "assets" / "arduino"


def export_firmware(destination: str | Path) -> list[Path]:
    """Скопировать исходники прошивки Arduino и лицензию в выбранный каталог."""
    source = firmware_dir()
    dest = Path(destination) / "SpdReaderWriter"
    dest.mkdir(parents=True, exist_ok=True)
    copied: list[Path] = []
    for name in ("SpdReaderWriter.ino", "SpdReaderWriterSettings.h", "NOTICE.md", "LICENSE-GPL-3.0.txt"):
        src = source / name
        if src.exists():
            target = dest / name
            shutil.copyfile(src, target)
            copied.append(target)
    return copied
