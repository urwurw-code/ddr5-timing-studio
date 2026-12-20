from __future__ import annotations

from pathlib import Path

from ddr5studio.core.hardware import SerialPortInfo
from ddr5studio.gui import hardware_page as hw_gui

from test_hardware import FakeArduinoBackend, demo_bytes


def attach_fake(window, qapp, memory: bytes | None = None):
    fake = FakeArduinoBackend(memory)
    from ddr5studio.core.hardware import ArduinoClient

    page = window.hardware_page
    page._set_client(ArduinoClient(fake, timeout=0.5), fake, "COM9", 115200)
    page._update_controls()
    qapp.processEvents()
    return page, fake


def test_hardware_page_nav_connect_scan_read_and_rswp(window, qapp, tmp_path, monkeypatch):
    assert "hardware" in window.nav_buttons
    window._on_nav("hardware")
    qapp.processEvents()
    page = window.hardware_page
    assert window.active_page == "hardware"
    assert not page.write_btn.isEnabled()  # нет открытого документа
    # Подключаемся через штатный _connect, подменив serial-бэкенд и список портов
    fake = FakeArduinoBackend()
    monkeypatch.setattr(hw_gui, "list_serial_ports", lambda: [SerialPortInfo("COM9", "Arduino Uno", "USB")])
    monkeypatch.setattr(hw_gui, "SerialBackend", lambda port, baudrate=115200: fake)
    page._populate_ports()
    assert page.selected_port() == "COM9"
    page._connect()
    qapp.processEvents()
    assert page.client is not None and page.client.backend is fake
    assert "Подключено" in page.conn_label.text()
    assert page.fw_label.isVisible() and "20231207" in page.fw_label.text()
    assert "DDR5 offline да" in page.fw_label.text()
    # Сканирование и чтение SPD в файл
    page._scan()
    qapp.processEvents()
    assert page.address() == 0x50
    assert page.devices[0x50].is_ddr5 and page.devices[0x50].size == 1024
    assert "DDR5 SPD5 Hub" in page.device_label.text()
    assert "DDR5" in page.addr_combo.currentText()
    page._read_to_file()
    qapp.processEvents()
    assert page.last_read_path is not None and page.last_read_path.exists()
    assert page.last_read_path.parent == window.data_dir / "readings"
    assert page.last_read_path.read_bytes() == demo_bytes()
    assert window.current_doc is not None and window.current_doc.file_name == page.last_read_path.name
    assert window.current_doc.file.base_crc_ok
    assert page.write_btn.isEnabled()
    # RSWP: статус, включение блока 2, снятие всей защиты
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
    # Отключение штатной кнопкой закрывает бэкенд
    page._disconnect()
    assert fake.closed and page.client is None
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
    # Раньше выбирался первый COM вообще (COM1); теперь — USB-UART Arduino.
    assert page.selected_port() == "COM7"
    assert "CH340" in page.port_combo.currentText()
    # Ручной ввод порта в редактируемом поле имеет приоритет над данными старого item
    page.port_combo.setEditText("COM12")
    assert page.selected_port() == "COM12"
    # После обновления списка выбранный вручную порт не подменяется старым item
    ports[:] = [SerialPortInfo("COM3", "Arduino Uno (COM3)", "USB VID:PID=2341:0043")]
    page._populate_ports()
    assert page.selected_port() == "COM3"
    assert page.find_arduino_btn.isEnabled()


def test_find_arduino_skips_dead_port_and_connect_autoscans(window, qapp, tmp_path, monkeypatch):
    from ddr5studio.core.hardware import HardwareError

    window._on_nav("hardware")
    page = window.hardware_page
    fake = FakeArduinoBackend()

    class DeadBackend:
        def write(self, data):
            raise HardwareError("порт занят")

        def read_exact(self, count, timeout):
            raise HardwareError("таймаут")

        def reset_input_buffer(self):
            pass

        def reset_output_buffer(self):
            pass

        def close(self):
            pass

    ports = [
        SerialPortInfo("COM1", "Arduino Uno (COM1)", "USB"),
        SerialPortInfo("COM5", "USB-SERIAL CH340 (COM5)", "USB"),
    ]
    monkeypatch.setattr(hw_gui, "list_serial_ports", lambda: ports)
    monkeypatch.setattr(hw_gui, "SerialBackend", lambda port, baudrate=115200: DeadBackend() if port == "COM1" else fake)
    page._populate_ports()
    page._find_arduino()
    qapp.processEvents()
    assert page.selected_port() == "COM5"
    assert page.client is not None and page.client.backend is fake
    log = page.log_view.toPlainText()
    assert "Поиск Arduino на COM1" in log and "Arduino найден на COM5" in log
    # После подключения автоматически выполняется сканирование шины
    assert page.address() == 0x50 and 0x50 in page.devices
    assert page.devices[0x50].is_ddr5 and page.read_btn.isEnabled()
    # Диагностический журнал сохраняется на диск рядом с данными
    assert (window.data_dir / "logs" / "hardware.log").exists()
    assert "Arduino найден на COM5" in (window.data_dir / "logs" / "hardware.log").read_text(encoding="utf-8")


def test_hardware_write_confirmation_backup_cancel_and_apply(window, qapp, tmp_path, monkeypatch):
    window.open_demo()
    qapp.processEvents()
    window._on_nav("hardware")
    qapp.processEvents()
    page, fake = attach_fake(window, qapp)
    doc = window.current_doc
    assert doc is not None and page.write_btn.isEnabled()
    original = bytes(fake.memory)
    # Меняем Part Number — документ dirty, байты должны уйти в планку
    doc.file.set_part_number("HW TEST 2.4")
    window.refresh_all()
    page = window.hardware_page
    # после refresh_all страница та же; подключаем заново, т.к. тест мог пересоздать только ссылку
    page, fake = attach_fake(window, qapp, bytes(fake.memory)) if page.client is None else (page, fake)
    doc = window.current_doc
    assert page.write_status.text() == ""
    assert "несохранённые" in page.write_source_label.text()
    calls: list[dict] = []
    monkeypatch.setattr(
        hw_gui, "ask_confirm",
        lambda *a, **k: calls.append({"title": a[1], "message": a[2], "detail": k.get("detail", ""), "confirm": k.get("confirm_text", "")}) or False,
    )
    # Отмена: планка не меняется, но резервная копия снята
    page._write_current()
    assert len(calls) == 1 and calls[0]["title"] == "Записать SPD в планку?"
    assert "Резервная копия" in calls[0]["detail"] and "Изменится" in calls[0]["detail"]
    assert bytes(fake.memory) == original and doc.dirty
    backups = list((window.backup_dir / "hardware").glob("*.spd.bak"))
    assert len(backups) == 1 and backups[0].read_bytes() == original
    # Подтверждение: записываются только изменённые страницы, затем проверка чтением
    monkeypatch.setattr(hw_gui, "ask_confirm", lambda *a, **k: True)
    page._write_current()
    qapp.processEvents()
    assert bytes(fake.memory) == doc.file.snapshot()
    assert fake.page_writes and all(off % 16 == 0 for off, _ in fake.page_writes)
    assert page.write_status.text().startswith("Записано ") and "проверка чтением OK" in page.write_status.text()
    assert "Запись успешна" in page.log_view.toPlainText()
    # Повторная запись без изменений не делает page-write и не плодит бэкапы
    writes_before = len(fake.page_writes)
    backups_before = len(list((window.backup_dir / "hardware").glob("*.spd.bak")))
    page._write_current()
    assert len(fake.page_writes) == writes_before
    assert page.write_status.text().startswith("Совпадает")
    assert len(list((window.backup_dir / "hardware").glob("*.spd.bak"))) == backups_before


def test_hardware_write_blocked_by_rswp_shows_error_and_saves_backup(window, qapp, tmp_path, monkeypatch):
    window.open_demo()
    qapp.processEvents()
    window._on_nav("hardware")
    page, fake = attach_fake(window, qapp)
    doc = window.current_doc
    doc.file.set_part_number("PROTECTED")
    fake.rswp[8] = True  # Part Number находится в байтах 521..550 → блок 8 (512..575)
    errors: list[tuple[str, str]] = []
    monkeypatch.setattr(window, "show_error", lambda title, message: errors.append((title, message)))
    monkeypatch.setattr(hw_gui, "ask_confirm", lambda *a, **k: True)
    page._write_current()
    qapp.processEvents()
    assert errors and errors[0][0] == "Не удалось записать SPD"
    assert "страницу" in errors[0][1]
    assert page.write_status.text().startswith("Ошибка записи")
    assert list((window.backup_dir / "hardware").glob("*.spd.bak"))


def test_hardware_firmware_export_and_theme_rebuild_disconnects(window, qapp, tmp_path, monkeypatch):
    window._on_nav("hardware")
    page, fake = attach_fake(window, qapp)
    assert window.hardware_page.client is not None
    # Сохранение исходников прошивки через диалог выбора папки
    monkeypatch.setattr(hw_gui.QFileDialog, "getExistingDirectory", lambda *a, **k: str(tmp_path))
    page._save_firmware()
    out = tmp_path / "SpdReaderWriter"
    assert (out / "SpdReaderWriter.ino").exists() and (out / "SpdReaderWriterSettings.h").exists()
    assert (out / "LICENSE-GPL-3.0.txt").exists()
    assert "Исходники прошивки сохранены" in page.log_view.toPlainText()
    # Смена темы пересоздаёт страницу и корректно закрывает старый COM-порт
    old_page = window.hardware_page
    assert window.set_theme("dark_ocean")
    qapp.processEvents()
    assert fake.closed and old_page.client is None
    assert window.hardware_page is not old_page and window.hardware_page.client is None
    assert window.active_page == "hardware"
    assert window.set_theme("light_day")
    qapp.processEvents()
    assert window.active_page == "hardware"
