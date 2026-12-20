from __future__ import annotations

from pathlib import Path

import pytest

from ddr5studio.core.hardware import (
    CMD_DDR4_DETECT,
    CMD_DDR5_DETECT,
    CMD_GET,
    CMD_PROBE_ADDRESS,
    CMD_PSWP,
    CMD_READ_BYTE,
    CMD_RSWP,
    CMD_RSWP_REPORT,
    CMD_SCAN_BUS,
    CMD_SIZE,
    CMD_TEST,
    CMD_VERSION,
    CMD_WRITE_PAGE,
    CMD_WRITE_TEST,
    SPD_SIZE,
    ArduinoClient,
    HardwareError,
    HardwareSession,
    export_firmware,
    firmware_dir,
    save_hardware_backup,
)
from ddr5studio.core.spd import SpdFile


def demo_bytes() -> bytes:
    asset = Path(__file__).resolve().parents[1] / "src" / "ddr5studio" / "assets" / "demo_ddr5_6800.spd"
    return asset.read_bytes()


class FakeArduinoBackend:
    """Эмулятор прошивки SpdReaderWriter.ino на уровне serial-потока."""

    def __init__(self, memory: bytes | None = None, address: int = 0x50) -> None:
        self.memory = bytearray(memory if memory is not None else demo_bytes())
        self.address = address
        self.out = bytearray()
        self.page_writes: list[tuple[int, bytes]] = []
        self.commands: list[int] = []
        self.rswp = [False] * 16
        self.rswp_support = 1 << 5
        self.writable = True
        self.pswp = False
        self.closed = False
        self.fail_write_page = False
        self.corrupt_next_checksum = False

    # --- serial backend protocol
    def write(self, data: bytes) -> None:
        data = bytes(data)
        self.commands.append(data[0])
        self._handle(data)

    def read_exact(self, count: int, timeout: float) -> bytes:
        if len(self.out) < count:
            raise HardwareError("FakeArduino: таймаут")
        chunk = bytes(self.out[:count])
        del self.out[:count]
        return chunk

    def reset_input_buffer(self) -> None:
        self.out.clear()

    def reset_output_buffer(self) -> None:
        pass

    def close(self) -> None:
        self.closed = True

    # --- firmware emulation
    def _respond(self, body: list[int] | bytes) -> None:
        body = bytes(body)
        chk = (sum(body) + (1 if self.corrupt_next_checksum else 0)) & 0xFF
        self.corrupt_next_checksum = False
        self.out.extend(b"&")
        self.out.append(len(body))
        self.out.extend(body)
        self.out.append(chk)

    def _handle(self, c: bytes) -> None:
        cmd = c[0]
        if cmd == CMD_TEST:
            self._respond([1])
        elif cmd == CMD_VERSION:
            self._respond((20231207).to_bytes(4, "little"))
        elif cmd == CMD_SCAN_BUS:
            self._respond([1 << (self.address - 0x50)])
        elif cmd == CMD_PROBE_ADDRESS:
            self._respond([1 if c[1] == self.address else 0])
        elif cmd == CMD_DDR5_DETECT:
            self._respond([1 if c[1] == self.address else 0])
        elif cmd == CMD_DDR4_DETECT:
            self._respond([0])
        elif cmd == CMD_SIZE:
            self._respond([3 if c[1] == self.address else 0])
        elif cmd == CMD_READ_BYTE:
            offset = (c[2] << 8) | c[3]
            count = c[4]
            self._respond(self.memory[offset : offset + count])
        elif cmd == CMD_WRITE_PAGE:
            offset = (c[2] << 8) | c[3]
            count = c[4]
            payload = c[5 : 5 + count]
            block = offset // 64
            if (
                self.fail_write_page
                or not self.writable
                or self.rswp[block]
                or count == 0
                or count > 16
                or offset % 16 + count > 16
            ):
                self._respond([0])
                return
            self.memory[offset : offset + count] = payload
            self.page_writes.append((offset, payload))
            self._respond([1])
        elif cmd == CMD_WRITE_TEST:
            offset = (c[2] << 8) | c[3]
            self._respond([1 if self.writable and not self.rswp[offset // 64] else 0])
        elif cmd == CMD_RSWP:
            block = c[2]
            state = c[3]
            if state == CMD_GET:
                self._respond([1 if 0 <= block < 16 and self.rswp[block] else 0])
            elif state == 1:
                if 0 <= block < 16:
                    self.rswp[block] = True
                    self._respond([1])
                else:
                    self._respond([0])
            else:
                self.rswp = [False] * 16
                self._respond([1])
        elif cmd == CMD_RSWP_REPORT:
            self._respond([self.rswp_support])
        elif cmd == CMD_PSWP:
            state = c[2]
            if state == CMD_GET:
                # Как прошивка: true = PSWP НЕ установлена
                self._respond([0 if self.pswp else 1])
            else:
                self._respond([0])  # для DDR5 прошивка не поддерживает PSWP
        else:
            self._respond([0])


def make_client(tmp_path) -> tuple[FakeArduinoBackend, ArduinoClient, HardwareSession]:
    fake = FakeArduinoBackend()
    client = ArduinoClient(fake, timeout=0.5)
    return fake, client, HardwareSession(client)


def test_protocol_identification_scan_and_read(tmp_path):
    fake, client, session = make_client(tmp_path)
    assert client.test() is True
    assert client.version() == 20231207
    assert fake.commands[0] == CMD_TEST and fake.commands[1] == CMD_VERSION
    assert client.scan() == [0x50]
    assert client.probe(0x50) and not client.probe(0x51)
    info = session.identify(0x50)
    assert info.is_ddr5 and not info.is_ddr4 and info.size == SPD_SIZE and info.probed
    assert not session.identify(0x51).probed
    assert client.rswp_report() & (1 << 5)
    calls: list[tuple[int, int]] = []
    data = session.read_spd(0x50, SPD_SIZE, progress=lambda done, total: calls.append((done, total)))
    assert data == demo_bytes()
    assert calls[0] == (0, SPD_SIZE) and calls[-1] == (SPD_SIZE, SPD_SIZE)
    assert all(total == SPD_SIZE for _, total in calls)
    assert client.pswp_get(0x50) is False
    client.close()
    assert fake.closed


def test_protocol_rejects_bad_checksum_and_wrong_length(tmp_path):
    fake, client, _ = make_client(tmp_path)
    fake.corrupt_next_checksum = True
    with pytest.raises(HardwareError, match="Контрольная сумма"):
        client.test()
    with pytest.raises(HardwareError, match="от 1 до 32"):
        client.read(0x50, 0, 64)


def test_scan_and_identify_fallbacks_for_quirky_firmware(tmp_path):
    class QuirkyBackend(FakeArduinoBackend):
        """ScanBus/Ddr5Detect возвращают 0, но планка читается и отвечает на Probe."""

        def _handle(self, c: bytes) -> None:
            if c and c[0] in (CMD_SCAN_BUS, CMD_DDR5_DETECT, CMD_DDR4_DETECT):
                self._respond([0])
                return
            super()._handle(c)

    fake = QuirkyBackend()
    session = HardwareSession(ArduinoClient(fake, timeout=0.5))
    # ScanBus вернул 0 — срабатывает перебор адресов через ProbeAddress
    assert session.scan() == [0x50]
    # Аппаратное определение не сработало — тип определяется по байту 0x02 = 0x12
    info = session.identify(0x50)
    assert info.probed and info.is_ddr5 and not info.is_ddr4 and info.size == SPD_SIZE
    assert session.read_spd(0x50, 64) == demo_bytes()[:64]


def test_write_updates_only_changed_pages_and_verifies(tmp_path):
    fake, client, session = make_client(tmp_path)
    before = bytes(fake.memory)
    desired = bytearray(before)
    desired[100] ^= 0x5A  # страница 96..111
    desired[500] ^= 0x33  # страница 496..511
    report = session.write_spd(0x50, bytes(desired), current=before)
    assert report.verified is True
    assert report.changed_bytes == 2
    assert report.pages_written == 2 and report.bytes_written == 32
    assert bytes(fake.memory) == bytes(desired)
    assert [off for off, _ in fake.page_writes] == [96, 496]
    # Повторная запись того же образа не трогает EEPROM
    fake.page_writes.clear()
    report2 = session.write_spd(0x50, bytes(desired), current=bytes(fake.memory))
    assert report2.changed_bytes == 0 and report2.pages_written == 0 and report2.bytes_written == 0
    assert report2.verified is True and fake.page_writes == []
    # Некорректный образ отклоняется до записи
    bad = bytearray(desired)
    bad[2] = 0x0C
    with pytest.raises(HardwareError, match="не DDR5"):
        session.write_spd(0x50, bytes(bad), current=bytes(fake.memory))
    with pytest.raises(HardwareError, match="1024"):
        session.write_spd(0x50, bytes(desired[:512]), current=bytes(fake.memory))


def test_write_respects_rswp_and_detects_verification_failure(tmp_path):
    fake, client, session = make_client(tmp_path)
    original = bytes(fake.memory)
    desired = bytearray(original)
    desired[100] ^= 0xFF
    # Блок 1 (смещения 64..127) защищён — запись должна завершиться ошибкой
    assert client.rswp_set(0x50, 1) is True
    assert client.rswp_get(0x50, 1) is True
    assert client.write_test(0x50, 100) is False
    with pytest.raises(HardwareError, match="страницу"):
        session.write_spd(0x50, bytes(desired), current=original)
    assert bytes(fake.memory) == original
    assert session.rswp_status(0x50)[1] is True and sum(session.rswp_status(0x50)) == 1
    assert client.rswp_clear(0x50) is True
    assert session.rswp_status(0x50) == [False] * 16
    # Имитируем сбой проверки: запись «прошла», но память не изменилась
    class SilentFail(FakeArduinoBackend):
        def _handle(self, c: bytes) -> None:
            if c and c[0] == CMD_WRITE_PAGE:
                self._respond([1])  # притворяемся, что записали
                return
            super()._handle(c)
    fake2 = SilentFail()
    session2 = HardwareSession(ArduinoClient(fake2, timeout=0.5))
    report = session2.write_spd(0x50, bytes(desired), current=original)
    assert report.pages_written == 1 and report.verified is False
    assert bytes(fake2.memory) == original


def test_backup_and_firmware_export(tmp_path):
    data = demo_bytes()
    p1 = save_hardware_backup(tmp_path / "backups" / "hardware", 0x50, data)
    p2 = save_hardware_backup(tmp_path / "backups" / "hardware", 0x50, data + b"x")
    assert p1 != p2 and p1.read_bytes() == data and p2.read_bytes() == data + b"x"
    assert p1.name.startswith("spd_0x50_") and p1.name.endswith(".spd.bak")
    # Исходники прошивки Arduino входят в поставку
    assert (firmware_dir() / "SpdReaderWriter.ino").exists()
    copied = export_firmware(tmp_path / "out")
    names = {p.name for p in copied}
    assert {"SpdReaderWriter.ino", "SpdReaderWriterSettings.h", "NOTICE.md", "LICENSE-GPL-3.0.txt"} <= names
    assert all(p.parent == tmp_path / "out" / "SpdReaderWriter" for p in copied)
    text = (tmp_path / "out" / "SpdReaderWriter" / "SpdReaderWriter.ino").read_text(encoding="utf-8")
    assert "SPD-Reader-Writer" in text and "SpdReaderWriterSettings.h" in text
    assert "GNU GENERAL PUBLIC LICENSE" in (tmp_path / "out" / "SpdReaderWriter" / "LICENSE-GPL-3.0.txt").read_text(encoding="utf-8")
