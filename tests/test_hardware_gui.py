from __future__ import annotations

from pathlib import Path

import pytest

from ddr5studio.core.hardware import SerialPortInfo
from ddr5studio.core.spdrw import (
    BridgeDevice,
    BridgeInfo,
    BridgeRswpStatus,
    BridgeWriteReport,
    UpstreamError,
)
from ddr5studio.gui import hardware_page as hw_gui


def demo_bytes() -> bytes:
    return (Path(__file__).resolve().parents[1] / "src" / "ddr5studio" / "assets" / "demo_ddr5_6800.spd").read_bytes()


class FakeBridge:
    """Подмена UpstreamBridge (SPD-Reader-Writer Core) без COM-порта и DLL."""

    def __init__(self, memory: bytes | None = None) -> None:
        self.memory = bytearray(memory if memory is not None else demo_bytes())
        self.rswp = [False] * 16
        self.rswp_support = 1 << 5
        self.find_ports = ["COM5"]
        self.read_calls: list[Path] = []
        self.write_calls: list[Path] = []
        self.info_calls: list[tuple[str, int]] = []
        self.scan_calls: list[str] = []
        self.fail_info = False
        self.fail_write: str | None = None

    def info(self, port: str, baud: int = 115200) -> BridgeInfo:
        self.info_calls.append((port, baud))
        if self.fail_info:
            raise UpstreamError("Could not connect to the device on port " + port)
        return BridgeInfo(port, 20231207, self.rswp_support)

    def find_arduino(self) -> list[str]:
        return list(self.find_ports)

    def scan(self, port: str, baud: int = 115200) -> list[int]:
        self.scan_calls.append(port)
        return [0x50]

    def identify(self, port: str, address: int, baud: int = 115200) -> BridgeDevice:
        if address != 0x50:
            return BridgeDevice(address, "UNKNOWN", 0, False, False, probed=False)
        return BridgeDevice(address, "DDR5", 1024, True, False, probed=True)

    def read(self, port: str, address: int, destination, baud: int = 115200) -> bytes:
        dest = Path(destination)
        dest.parent.mkdir(parents=True, exist_ok=True)
        data = bytes(self.memory)
        dest.write_bytes(data)
        self.read_calls.append(dest)
        return data

    def write(self, port: str, address: int, source, baud: int = 115200) -> BridgeWriteReport:
        src = Path(source)
        wanted = src.read_bytes()
        if self.fail_write:
            raise UpstreamError(self.fail_write)
        changed = sum(1 for a, b in zip(self.memory, wanted) if a != b)
        pages = []
        for off in range(0, 1024, 16):
            page = wanted[off : off + 16]
            if bytes(self.memory[off : off + 16]) != page:
                if self.rswp[off // 64]:
                    raise UpstreamError(f"Unable to write page at offset {off}")
                pages.append(off)
        for off in pages:
            self.memory[off : off + 16] = wanted[off : off + 16]
        self.write_calls.append(src)
        return BridgeWriteReport(changed, len(pages), len(pages) * 16, True)

    def rswp_status(self, port: str, address: int, baud: int = 115200) -> BridgeRswpStatus:
        mask = sum((1 << i) for i, v in enumerate(self.rswp) if v)
        return BridgeRswpStatus(mask, "".join("1" if v else "0" for v in self.rswp), self.rswp_support)

    def rswp_set(self, port: str, address: int, block: int, baud: int = 115200) -> bool:
        if not 0 <= block < 16:
            return False
        self.rswp[block] = True
        return True

    def rswp_clear(self, port: str, address: int, baud: int = 115200) -> bool:
        self.rswp = [False] * 16
        return True


def attach_fake(window, qapp, memory: bytes | None = None, *, port: str = "COM9") -> tuple[object, FakeBridge]:
    page = window.hardware_page
    fake = FakeBridge(memory)
    page.bridge = fake
    page.port_combo.setEditText(port)
    page._connect()
    qapp.processEvents()
    return page, fake


def test_hardware_page_nav_connect_scan_read_and_rswp(window, qapp, tmp_path, monkeypatch):
    assert "hardware" in window.nav_buttons
    window._on_nav("hardware")
    qapp.processEvents()
    page = window.hardware_page
    assert window.active_page == "hardware"
    assert not page.write_btn.isEnabled()
    fake = FakeBridge()
    page.bridge = fake
    monkeypatch.setattr(hw_gui, "list_serial_ports", lambda: [SerialPortInfo("COM9", "Arduino Uno", "USB")])
    page._populate_ports()
    assert page.selected_port() == "COM9"
    # Подключение идёт через официальное ядро SPD-Reader-Writer; тот же вызов делает автосканирование
    page._connect()
    qapp.processEvents()
    assert page.connected_port == "COM9" and fake.info_calls == [("COM9", 115200)]
    assert "Подключено" in page.conn_label.text()
    assert "SPD-Reader-Writer Core" in page.log_view.toPlainText()
    assert page.fw_label.isVisible() and "20231207" in page.fw_label.text()
    assert "DDR5 offline да" in page.fw_label.text()
    assert fake.scan_calls == ["COM9"]
    assert page.address() == 0x50 and page.devices[0x50].is_ddr5 and page.devices[0x50].size == 1024
    assert "DDR5 SPD5 Hub" in page.device_label.text()
    # Чтение SPD: файл создаёт мост SPD-Reader-Writer, приложение проверяет и открывает его
    page._read_to_file()
    qapp.processEvents()
    assert page.last_read_path is not None and page.last_read_path.exists()
    assert page.last_read_path.parent == window.data_dir / "readings"
    assert page.last_read_path.read_bytes() == demo_bytes()
    assert fake.read_calls == [page.last_read_path]
    assert window.current_doc is not None and window.current_doc.file_name == page.last_read_path.name
    assert window.current_doc.file.base_crc_ok
    assert page.write_btn.isEnabled()
    # RSWP: статус/включение/снятие также через мост SPD-Reader-Writer
    page._refresh_rswp()
    assert page.rswp_badge.text() == "Защищено блоков: 0/16"
    assert page._rswp_states == [False] * 16
    monkeypatch.setattr(hw_gui, "ask_confirm", lambda *a, **k: True)
    page.rswp_block.setValue(2)
    page._set_rswp()
    qapp.processEvents()
    assert fake.rswp[2] is True
    assert page.rswp_badge.text() == "Защищено блоков: 1/16"
    assert "ЗАЩИЩЁН" in page.rswp_label.text()
    page._clear_rswp()
    qapp.processEvents()
    assert fake.rswp == [False] * 16
    assert page.rswp_badge.text() == "Защищено блоков: 0/16"
    assert "RSWP set" in page.log_view.toPlainText() and "RSWP clear" in page.log_view.toPlainText()
    page._disconnect()
    assert page.connected_port is None and page.connected_info is None
    assert not page.scan_btn.isEnabled() and not page.read_btn.isEnabled()


def test_port_refresh_prefers_arduino_and_keeps_manual_input(window, qapp, tmp_path, monkeypatch):
    window._on_nav("hardware")
    page = window.hardware_page
    ports = [
        SerialPortInfo("COM1", "Communications Port (COM1)", "ACPI\\PNP0501"),
        SerialPortInfo("COM7", "USB-SERIAL CH340 (COM7)", "USB VID:PID=1A86:7523"),
    ]
    monkeypatch.setattr(hw_gui, "list_serial_ports", lambda: ports)
    page._populate_ports()
    assert page.selected_port() == "COM7"
    assert "CH340" in page.port_combo.currentText()
    page.port_combo.setEditText("COM12")
    assert page.selected_port() == "COM12"
    ports[:] = [SerialPortInfo("COM3", "Arduino Uno (COM3)", "USB VID:PID=2341:0043")]
    page._populate_ports()
    assert page.selected_port() == "COM3"
    assert page.find_arduino_btn.isEnabled()


def test_find_arduino_uses_upstream_find_and_connect_autoscans(window, qapp, tmp_path, monkeypatch):
    window._on_nav("hardware")
    page = window.hardware_page
    fake = FakeBridge()
    fake.find_ports = ["COM5"]
    page.bridge = fake
    monkeypatch.setattr(hw_gui, "list_serial_ports", lambda: [SerialPortInfo("COM1", "Communications Port", "ACPI"), SerialPortInfo("COM5", "USB-SERIAL CH340", "USB")])
    page._populate_ports()
    page._find_arduino()
    qapp.processEvents()
    assert page.selected_port() == "COM5"
    assert page.connected_port == "COM5" and fake.scan_calls == ["COM5"]
    log = page.log_view.toPlainText()
    assert "Поиск Arduino через SPD-Reader-Writer" in log
    assert "Arduino найден через SPD-Reader-Writer: COM5" in log
    assert page.address() == 0x50 and 0x50 in page.devices
    assert page.devices[0x50].is_ddr5 and page.read_btn.isEnabled()
    assert (window.data_dir / "logs" / "hardware.log").exists()
    assert "Arduino найден через SPD-Reader-Writer: COM5" in (window.data_dir / "logs" / "hardware.log").read_text(encoding="utf-8")
    # Если SPD-Reader-Writer не нашёл Arduino — показываем ошибку, не оставляем «подключено»
    fake.find_ports = []
    errors: list[tuple[str, str]] = []
    monkeypatch.setattr(window, "show_error", lambda title, message: errors.append((title, message)))
    page._find_arduino()
    assert errors and errors[0][0] == "Arduino не найден"


def test_hardware_write_confirmation_backup_cancel_and_apply(window, qapp, tmp_path, monkeypatch):
    window.open_demo()
    qapp.processEvents()
    window._on_nav("hardware")
    page, fake = attach_fake(window, qapp)
    doc = window.current_doc
    assert doc is not None and page.write_btn.isEnabled()
    original = bytes(fake.memory)
    doc.file.set_part_number("HW TEST 2.5")
    window.refresh_all()
    page = window.hardware_page
    if page.connected_port is None:
        page.bridge = fake
        page.port_combo.setEditText("COM9")
        page._connect()
    doc = window.current_doc
    assert doc is not None
    calls: list[dict] = []
    monkeypatch.setattr(
        hw_gui, "ask_confirm",
        lambda *a, **k: calls.append({"title": a[1], "message": a[2], "detail": k.get("detail", "")}) or False,
    )
    # Отмена: планка не меняется, резервная копия уже снята ядром
    page._write_current()
    assert len(calls) == 1 and calls[0]["title"] == "Записать SPD в планку?"
    assert "Резервная копия" in calls[0]["detail"] and "Изменится" in calls[0]["detail"]
    assert bytes(fake.memory) == original and doc.dirty and fake.write_calls == []
    backups = list((window.backup_dir / "hardware").glob("*.spd.bak"))
    assert len(backups) == 1 and backups[0].read_bytes() == original
    # Подтверждение: мост записывает только изменённые страницы, приложение проверяет отчёт
    monkeypatch.setattr(hw_gui, "ask_confirm", lambda *a, **k: True)
    page._write_current()
    qapp.processEvents()
    assert bytes(fake.memory) == doc.file.snapshot()
    assert len(fake.write_calls) == 1
    assert page.write_status.text().startswith("Записано ") and "проверка чтением OK" in page.write_status.text()
    assert "Запись успешна (SPD-Reader-Writer)" in page.log_view.toPlainText()
    # Временный файл-источник удалён, резервная копия осталась
    assert not list((window.data_dir / "readings").glob("_pending_write_*.spd"))
    assert backups[0].exists()
    # Повторная запись без изменений: без записи и без нового бэкапа
    writes_before = len(fake.write_calls)
    backups_before = len(list((window.backup_dir / "hardware").glob("*.spd.bak")))
    page._write_current()
    assert len(fake.write_calls) == writes_before
    assert page.write_status.text().startswith("Совпадает")
    assert len(list((window.backup_dir / "hardware").glob("*.spd.bak"))) == backups_before


def test_hardware_write_error_from_bridge_saves_backup(window, qapp, tmp_path, monkeypatch):
    window.open_demo()
    qapp.processEvents()
    window._on_nav("hardware")
    page, fake = attach_fake(window, qapp)
    doc = window.current_doc
    doc.file.set_part_number("PROTECTED")
    fake.rswp[8] = True  # Part Number 521..550 → блок 8
    errors: list[tuple[str, str]] = []
    monkeypatch.setattr(window, "show_error", lambda title, message: errors.append((title, message)))
    monkeypatch.setattr(hw_gui, "ask_confirm", lambda *a, **k: True)
    page._write_current()
    qapp.processEvents()
    assert errors and errors[0][0] == "Не удалось записать SPD"
    assert "Unable to write page" in errors[0][1]
    assert page.write_status.text().startswith("Ошибка записи")
    assert list((window.backup_dir / "hardware").glob("*.spd.bak"))
    assert not list((window.data_dir / "readings").glob("_pending_write_*.spd"))


def test_hardware_firmware_export_and_theme_rebuild_disconnects(window, qapp, tmp_path, monkeypatch):
    window._on_nav("hardware")
    page, fake = attach_fake(window, qapp)
    assert page.connected_port == "COM9"
    monkeypatch.setattr(hw_gui.QFileDialog, "getExistingDirectory", lambda *a, **k: str(tmp_path))
    page._save_firmware()
    out = tmp_path / "SpdReaderWriter"
    assert (out / "SpdReaderWriter.ino").exists() and (out / "SpdReaderWriterSettings.h").exists()
    assert (out / "LICENSE-GPL-3.0.txt").exists()
    assert "Исходники прошивки сохранены" in page.log_view.toPlainText()
    # Смена темы пересоздаёт страницу; старое состояние подключения сбрасывается
    old_page = window.hardware_page
    assert window.set_theme("dark_ocean")
    qapp.processEvents()
    assert old_page.connected_port is None
    assert window.hardware_page is not old_page and window.hardware_page.connected_port is None
    assert window.active_page == "hardware"
    assert window.set_theme("light_day")
    qapp.processEvents()
    assert window.active_page == "hardware"

