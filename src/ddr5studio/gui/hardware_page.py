"""Страница работы с реальной планкой SPD через Arduino (протокол SPD-Reader-Writer)."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ..core.hardware import (
    SPD_SIZE,
    ArduinoClient,
    DeviceInfo,
    HardwareError,
    HardwareSession,
    HardwareUnavailable,
    SerialBackend,
    SerialPortInfo,
    WriteReport,
    export_firmware,
    firmware_dir,
    list_serial_ports,
    save_hardware_backup,
    serial_available,
)
from ..core.spd import SpdFile
from . import theme
from .dialogs import ask_confirm
from .widgets import Card, Badge, icon_label, label, make_button, repolish

if TYPE_CHECKING:
    from .main_window import MainWindow


BAUD_RATES = (115200, 57600, 230400, 1000000)


class HardwarePage(QWidget):
    def __init__(self, host: "MainWindow") -> None:
        super().__init__(host)
        self.host = host
        self.backend = None
        self.client: ArduinoClient | None = None
        self.session: HardwareSession | None = None
        self.devices: dict[int, DeviceInfo] = {}
        self.last_read_path: Path | None = None
        self._build_ui()
        self._populate_ports()
        self._update_controls()

    # ------------------------------------------------------------------ UI
    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setObjectName("HardwareScroll")
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(0, 0, 12, 8)
        lay.setSpacing(14)
        scroll.setWidget(body)
        outer.addWidget(scroll)

        self.title_label = label("Планка SPD через Arduino", "PageTitle")
        lay.addWidget(self.title_label)
        self.subtitle_label = label(
            "Чтение и запись SPD по I2C через Arduino с прошивкой SPD-Reader-Writer. "
            "Работает только с подключённым программатором; без него редактор файлов полностью доступен.",
            "PageSubtitle",
            wrap=True,
        )
        lay.addWidget(self.subtitle_label)

        # --- Подключение
        conn = Card()
        cl = QVBoxLayout(conn)
        cl.setContentsMargins(18, 14, 18, 14)
        cl.setSpacing(9)
        ch = QHBoxLayout()
        ch.addWidget(icon_label("zap", theme.ACCENT, 18))
        ch.addWidget(label("ПОДКЛЮЧЕНИЕ ПРОГРАММАТОРА", "CardTitle"))
        ch.addStretch(1)
        self.conn_badge = Badge("Не подключён", "neutral")
        ch.addWidget(self.conn_badge)
        cl.addLayout(ch)
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(label("COM-порт", "FieldCaption"))
        self.port_combo = QComboBox()
        self.port_combo.setEditable(True)
        self.port_combo.setMinimumWidth(190)
        self.port_combo.setObjectName("HardwarePortCombo")
        self.port_combo.setToolTip("COM-порт Arduino. Можно ввести вручную, например COM3.")
        row.addWidget(self.port_combo)
        self.refresh_ports_btn = make_button("Обновить", "refresh", "ghost", icon_size=14)
        self.refresh_ports_btn.clicked.connect(self._populate_ports)
        row.addWidget(self.refresh_ports_btn)
        self.find_arduino_btn = make_button("Найти Arduino", "search", "ghost", icon_size=14)
        self.find_arduino_btn.setToolTip("Перебрать COM-порты и найти плату, отвечающую на тест прошивки SpdReaderWriter.")
        self.find_arduino_btn.clicked.connect(self._find_arduino)
        row.addWidget(self.find_arduino_btn)
        row.addSpacing(8)
        row.addWidget(label("Скорость", "FieldCaption"))
        self.baud_combo = QComboBox()
        for b in BAUD_RATES:
            self.baud_combo.addItem(str(b), b)
        row.addWidget(self.baud_combo)
        self.connect_btn = make_button("Подключить", "power", "primary")
        self.connect_btn.clicked.connect(self._connect)
        row.addWidget(self.connect_btn)
        self.disconnect_btn = make_button("Отключить", "close", "ghost")
        self.disconnect_btn.clicked.connect(self._disconnect)
        row.addWidget(self.disconnect_btn)
        row.addStretch(1)
        cl.addLayout(row)
        self.conn_label = label(
            "Выберите COM-порт Arduino и нажмите «Подключить». Прошивка должна быть загружена из раздела «Прошивка Arduino» ниже.",
            "Muted",
            wrap=True,
        )
        cl.addWidget(self.conn_label)
        self.fw_label = label("", "Muted", wrap=True)
        self.fw_label.setVisible(False)
        cl.addWidget(self.fw_label)
        lay.addWidget(conn)

        # --- Планка и чтение
        mem = Card()
        ml = QVBoxLayout(mem)
        ml.setContentsMargins(18, 14, 18, 14)
        ml.setSpacing(9)
        mh = QHBoxLayout()
        mh.addWidget(icon_label("chip", theme.ACCENT, 18))
        mh.addWidget(label("ПЛАНКА НА ШИНЕ I2C", "CardTitle"))
        mh.addStretch(1)
        ml.addLayout(mh)
        row2 = QHBoxLayout()
        row2.setSpacing(8)
        row2.addWidget(label("Адрес SPD", "FieldCaption"))
        self.addr_combo = QComboBox()
        for a in range(0x50, 0x58):
            self.addr_combo.addItem(f"0x{a:02X} ({a})", a)
        self.addr_combo.currentIndexChanged.connect(self._on_address_changed)
        row2.addWidget(self.addr_combo)
        self.scan_btn = make_button("Сканировать шину", "search", "secondary")
        self.scan_btn.clicked.connect(self._scan)
        row2.addWidget(self.scan_btn)
        self.identify_btn = make_button("Определить тип", "info", "ghost")
        self.identify_btn.clicked.connect(self._identify_selected)
        row2.addWidget(self.identify_btn)
        row2.addStretch(1)
        ml.addLayout(row2)
        self.device_label = label("Планка не выбрана. Нажмите «Сканировать шину».", "Muted", wrap=True)
        ml.addWidget(self.device_label)
        row3 = QHBoxLayout()
        row3.setSpacing(8)
        self.read_btn = make_button("Прочитать SPD в файл", "download", "primary")
        self.read_btn.clicked.connect(self._read_to_file)
        row3.addWidget(self.read_btn)
        self.read_info = label("Будет создан новый файл в папке readings рядом с данными программы.", "Faint", wrap=True)
        row3.addWidget(self.read_info, 1)
        ml.addLayout(row3)
        lay.addWidget(mem)

        # --- Запись
        wr = Card()
        wl = QVBoxLayout(wr)
        wl.setContentsMargins(18, 14, 18, 14)
        wl.setSpacing(9)
        wh = QHBoxLayout()
        wh.addWidget(icon_label("save", theme.WARNING, 18))
        wh.addWidget(label("ЗАПИСЬ В ПЛАНКУ", "CardTitle"))
        wh.addStretch(1)
        wl.addLayout(wh)
        self.write_source_label = label("Открытый SPD-файл не выбран.", "Muted", wrap=True)
        wl.addWidget(self.write_source_label)
        warn = label(
            "Перед записью программа снимает текущий дамп в backups/hardware и меняет только отличающиеся 16-байтные страницы. "
            "Запись в EEPROM может сделать модуль неработоспособным при обрыве питания или связи. Не отключайте Arduino во время записи.",
            "Muted",
            wrap=True,
        )
        wl.addWidget(warn)
        wrow = QHBoxLayout()
        wrow.setSpacing(8)
        self.write_btn = make_button("Записать открытый SPD в планку", "save", "danger")
        self.write_btn.clicked.connect(self._write_current)
        wrow.addWidget(self.write_btn)
        self.write_status = label("", "Muted", wrap=True)
        wrow.addWidget(self.write_status, 1)
        wl.addLayout(wrow)
        lay.addWidget(wr)

        # --- RSWP
        rsw = Card()
        rl = QVBoxLayout(rsw)
        rl.setContentsMargins(18, 14, 18, 14)
        rl.setSpacing(9)
        rh = QHBoxLayout()
        rh.addWidget(icon_label("shield", theme.ACCENT, 18))
        rh.addWidget(label("ОБРАТИМАЯ ЗАЩИТА ОТ ЗАПИСИ (RSWP)", "CardTitle"))
        rh.addStretch(1)
        self.rswp_badge = Badge("Не проверено", "neutral")
        rh.addWidget(self.rswp_badge)
        rl.addLayout(rh)
        self.rswp_info = label(
            "Для DDR5 RSWP управляется через регистры SPD5 Hub (MR12/MR13) и доступна только в offline-режиме. "
            "Прошивка может включать и снимать защиту; PSWP для DDR5 не поддерживается.",
            "Muted",
            wrap=True,
        )
        rl.addWidget(self.rswp_info)
        rrow = QHBoxLayout()
        rrow.setSpacing(8)
        self.rswp_refresh_btn = make_button("Обновить статус", "refresh", "secondary")
        self.rswp_refresh_btn.clicked.connect(self._refresh_rswp)
        rrow.addWidget(self.rswp_refresh_btn)
        rrow.addWidget(label("Блок", "FieldCaption"))
        self.rswp_block = QSpinBox()
        self.rswp_block.setRange(0, 15)
        self.rswp_block.setToolTip("Блок RSWP для DDR5: 64 байта, всего 16 блоков.")
        self.rswp_block.valueChanged.connect(lambda _: self._show_rswp_block_state())
        rrow.addWidget(self.rswp_block)
        self.rswp_set_btn = make_button("Включить RSWP блока", "lock", "secondary")
        self.rswp_set_btn.clicked.connect(self._set_rswp)
        rrow.addWidget(self.rswp_set_btn)
        self.rswp_clear_btn = make_button("Снять всю RSWP", "lock", "ghost")
        self.rswp_clear_btn.clicked.connect(self._clear_rswp)
        rrow.addWidget(self.rswp_clear_btn)
        rrow.addStretch(1)
        rl.addLayout(rrow)
        self.rswp_label = label("", "Muted", wrap=True)
        rl.addWidget(self.rswp_label)
        lay.addWidget(rsw)

        # --- Прошивка
        fw = Card(flat=True)
        fl = QHBoxLayout(fw)
        fl.setContentsMargins(18, 12, 18, 12)
        fl.setSpacing(10)
        fl.addWidget(icon_label("file", theme.MUTED, 18))
        ftext = QVBoxLayout()
        ftext.setSpacing(2)
        ftext.addWidget(label("ПРОШИВКА ARDUINO", "CardTitle"))
        ftext.addWidget(label(
            "Прошейте Arduino скетчем SpdReaderWriter.ino из вложенных исходников (Arduino IDE, 115200 бод). "
            "Потребуется схема SPD-Reader-Writer с линией HV/SA1 для RSWP; для обычного чтения/записи достаточно I2C.",
            "Muted", wrap=True,
        ))
        fl.addLayout(ftext, 1)
        self.fw_export_btn = make_button("Сохранить прошивку…", "download", "secondary")
        self.fw_export_btn.clicked.connect(self._save_firmware)
        fl.addWidget(self.fw_export_btn)
        lay.addWidget(fw)

        # --- Журнал
        log_card = Card()
        log_l = QVBoxLayout(log_card)
        log_l.setContentsMargins(18, 12, 18, 12)
        log_l.setSpacing(6)
        log_l.addWidget(label("ЖУРНАЛ ОБМЕНА", "CardTitle"))
        self.log_view = QPlainTextEdit()
        self.log_view.setObjectName("HardwareLog")
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumHeight(130)
        self.log_view.setPlaceholderText("Здесь появятся сообщения о подключении, чтении, записи и защите…")
        log_l.addWidget(self.log_view)
        lay.addWidget(log_card)
        lay.addStretch(1)

    # ------------------------------------------------------------------ state
    def _log(self, text: str) -> None:
        stamp = datetime.now().strftime("%H:%M:%S")
        self.log_view.appendPlainText(f"[{stamp}] {text}")
        try:
            log_dir = Path(self.host.data_dir) / "logs"
            log_dir.mkdir(parents=True, exist_ok=True)
            with (log_dir / "hardware.log").open("a", encoding="utf-8") as fh:
                fh.write(f"{datetime.now().isoformat(timespec='seconds')} {text}\n")
        except Exception:
            pass

    def _populate_ports(self) -> None:
        current_device = self.selected_port()
        current_text = self.port_combo.currentText().strip()
        self.port_combo.clear()
        try:
            ports = list_serial_ports()
        except HardwareError as exc:
            self.port_combo.addItem("")
            self.conn_label.setText(str(exc))
            return
        self.port_combo.blockSignals(True)
        for p in ports:
            text = p.device + (f" — {p.description}" if p.description else "")
            self.port_combo.addItem(text, p.device)
        saved = str(self.host._settings.value("hardwarePort", "") or "")
        markers = ("arduino", "ch340", "ch341", "usb-serial", "usb serial", "ftdi", "cp210", "silicon labs", "wch", "usb2.0-serial", "acm")
        def is_arduino_like(p: SerialPortInfo) -> bool:
            hay = (p.description + " " + p.hwid + " " + p.device).lower()
            return any(m in hay for m in markers)
        arduino_indices = [i for i, p in enumerate(ports) if is_arduino_like(p)]
        # Приоритет: ранее выбранный/сохранённый USB-UART с признаками Arduino →
        # любой USB-UART Arduino → ранее выбранный/сохранённый порт → первый COM.
        # Раньше выбирался первый COM вообще, из-за чего на ПК с COM1 и Arduino
        # на COM3 подключение не работало.
        idx = -1
        for candidate in (current_device, saved):
            pos = self.port_combo.findData(candidate) if candidate else -1
            if pos >= 0 and pos in arduino_indices:
                idx = pos
                break
        if idx < 0 and arduino_indices:
            idx = arduino_indices[0]
        if idx < 0:
            for candidate in (current_device, saved):
                pos = self.port_combo.findData(candidate) if candidate else -1
                if pos >= 0:
                    idx = pos
                    break
        if idx < 0 and ports:
            idx = 0
        if not ports:
            self.port_combo.setEditText(current_text)
            self.conn_label.setText(
                "COM-порты не найдены. Подключите Arduino, установите драйвер USB-UART и нажмите «Обновить». "
                "Можно ввести порт вручную."
            )
        else:
            self.port_combo.setCurrentIndex(idx)
            if not current_text:
                self.conn_label.setText(
                    f"Найдено COM-портов: {len(ports)}. Выбран {ports[idx].device}"
                    + (f" — {ports[idx].description}" if ports[idx].description else "")
                    + ". Нажмите «Подключить»."
                )
        self.port_combo.blockSignals(False)
        self._update_controls()

    def selected_port(self) -> str:
        text = self.port_combo.currentText().strip()
        idx = self.port_combo.currentIndex()
        data = self.port_combo.currentData()
        if data and idx >= 0 and text == self.port_combo.itemText(idx):
            return str(data)
        # Пользователь мог ввести COM-порт вручную в редактируемом поле.
        return text.split(" — ", 1)[0].strip()

    def selected_baud(self) -> int:
        data = self.baud_combo.currentData()
        try:
            return int(data or self.baud_combo.currentText())
        except Exception:
            return 115200

    def address(self) -> int:
        return int(self.addr_combo.currentData() or 0x50)

    def _update_controls(self) -> None:
        connected = self.client is not None
        self.connect_btn.setEnabled(not connected)
        self.disconnect_btn.setEnabled(connected)
        self.refresh_ports_btn.setEnabled(not connected)
        self.find_arduino_btn.setEnabled(not connected)
        self.port_combo.setEnabled(not connected)
        self.baud_combo.setEnabled(not connected)
        for b in (self.scan_btn, self.identify_btn, self.read_btn, self.rswp_refresh_btn, self.rswp_set_btn, self.rswp_clear_btn):
            b.setEnabled(connected)
        self.write_btn.setEnabled(connected and self.host.current_doc is not None)
        self.conn_badge.setText("Подключено" if connected else "Не подключён")
        self.conn_badge.set_fmt("success" if connected else "neutral")
        self.refresh_from_document(self.host.current_doc.file if self.host.current_doc else None)

    def refresh_from_document(self, spd: SpdFile | None) -> None:
        doc = self.host.current_doc
        if doc is None:
            self.write_source_label.setText("Открытый SPD-файл не выбран — запись в планку недоступна.")
            self.write_status.setText("")
        else:
            name = doc.file_name
            extra = " · есть несохранённые изменения" if doc.dirty else ""
            crc = "CRC OK" if doc.file.base_crc_ok else "CRC JEDEC неверен"
            self.write_source_label.setText(f"Источник: {name} · {len(doc.file.snapshot())} байт · {crc}{extra}")
            if not doc.dirty:
                self.write_status.setText("")
        self.write_btn.setEnabled(self.client is not None and doc is not None)

    # ------------------------------------------------------------------ connection
    def _connect(self) -> None:
        port = self.selected_port()
        if not port:
            self.host.show_error("Не выбран COM-порт", "Подключите Arduino и выберите COM-порт в списке.")
            return
        baud = self.selected_baud()
        backend = None
        client = None
        try:
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            self._log(f"Открытие порта {port} @ {baud}…")
            backend = SerialBackend(port, baud)
            wait_boot = getattr(backend, "wait_boot", None)
            if callable(wait_boot):
                # Открытие COM-порта с DTR сбрасывает Arduino; даём загрузчику
                # время и только потом шлём тест. Иначе первый ответ может
                # прийти от загрузчика, а не от прошивки.
                wait_boot()
                QApplication.processEvents()
            client = ArduinoClient(backend, timeout=2.5)
            ok = False
            last_error: Exception | None = None
            for _ in range(8):
                try:
                    if client.test(timeout=1.0):
                        ok = True
                        break
                except HardwareError as exc:
                    last_error = exc
                QApplication.processEvents()
                import time

                time.sleep(0.2)
            if not ok:
                raise HardwareError(
                    "Arduino не ответил на тест связи. Проверьте COM-порт (кнопка «Найти Arduino»), скорость 115200 и что загружена прошивка SpdReaderWriter.ino "
                    "для AVR-платы (Uno/Nano/Mega)."
                    + (f" ({last_error})" if last_error else "")
                )
            self._set_client(client, backend, port, baud)
            self.host._settings.setValue("hardwarePort", port)
            self.host._settings.setValue("hardwareBaud", baud)
            ver: int | None = None
            report: int | None = None
            try:
                ver = client.version()
            except HardwareError as exc:
                self._log(f"Не удалось прочитать версию прошивки: {exc}")
            try:
                report = client.rswp_report()
            except HardwareError as exc:
                self._log(f"Не удалось прочитать возможности RSWP: {exc}")
            if ver is not None and report is not None:
                self.fw_label.setText(
                    f"Прошивка Arduino: {ver}  ·  возможности RSWP: DDR5 offline {'да' if report & (1 << 5) else 'нет'}, "
                    f"VHV/DDR4 {'да' if report & (1 << 4) else 'нет'}"
                )
                self.fw_label.setVisible(True)
            elif ver is not None:
                self.fw_label.setText(f"Прошивка Arduino: {ver}. Возможности RSWP не определены.")
                self.fw_label.setVisible(True)
            self._log(f"Подключено: {port} @ {baud}, Arduino ответил на тест связи.")
            self.conn_label.setText(f"Подключено: {port} @ {baud}. Нажмите «Сканировать шину», чтобы найти планку SPD.")
            self.host.toast("Arduino подключён", "success")
            self._scan()
        except Exception as exc:
            self._log(f"Ошибка подключения: {exc}")
            if client is not None:
                try:
                    client.close()
                except Exception:
                    pass
            elif backend is not None:
                try:
                    backend.close()
                except Exception:
                    pass
            self._set_client(None)
            self.host.show_error("Не удалось подключить Arduino", str(exc))
        finally:
            QApplication.restoreOverrideCursor()
            self._update_controls()

    def _find_arduino(self) -> None:
        """Перебрать COM-порты и подключиться к первому ответившему Arduino."""
        try:
            ports = list_serial_ports()
        except Exception as exc:
            self.host.show_error("Не удалось получить список COM-портов", str(exc))
            return
        if not ports:
            self.host.show_error("COM-порты не найдены", "Подключите Arduino, установите драйвер USB-UART и нажмите «Обновить».")
            return
        markers = ("arduino", "ch340", "ch341", "usb-serial", "usb serial", "ftdi", "cp210", "silicon labs", "wch", "usb2.0-serial", "acm")
        ordered = sorted(ports, key=lambda p: 0 if any(m in (p.description + " " + p.hwid).lower() for m in markers) else 1)
        found: str | None = None
        baud = self.selected_baud()
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            for p in ordered:
                backend = None
                client = None
                try:
                    self._log(f"Поиск Arduino на {p.device}…")
                    backend = SerialBackend(p.device, baud)
                    wait_boot = getattr(backend, "wait_boot", None)
                    if callable(wait_boot):
                        wait_boot(0.9)
                        QApplication.processEvents()
                    client = ArduinoClient(backend, timeout=0.8)
                    if client.test(timeout=1.0):
                        found = str(p.device)
                        self._log(f"Arduino найден на {found}.")
                        break
                except Exception as exc:
                    self._log(f"  {p.device}: нет ответа ({exc})")
                finally:
                    if client is not None:
                        try:
                            client.close()
                        except Exception:
                            pass
                    elif backend is not None:
                        try:
                            backend.close()
                        except Exception:
                            pass
        finally:
            QApplication.restoreOverrideCursor()
        if found is None:
            self.host.show_error(
                "Arduino не найден",
                "Ни один COM-порт не ответил на тест прошивки. Проверьте USB-кабель/драйвер, скорость 115200 и что прошит SpdReaderWriter.ino.",
            )
            return
        idx = self.port_combo.findData(found)
        if idx >= 0:
            self.port_combo.setCurrentIndex(idx)
        else:
            self.port_combo.setEditText(found)
        self.host.toast(f"Arduino найден: {found}", "success")
        self._connect()

    def _set_client(self, client: ArduinoClient | None, backend=None, port: str = "", baud: int = 115200) -> None:
        self.client = client
        self.backend = backend
        self.session = HardwareSession(client) if client is not None else None
        if client is None:
            self.fw_label.setVisible(False)
            self.conn_label.setText("Устройство отключено. Подключите Arduino, чтобы работать с планкой.")
            self.conn_badge.setText("Не подключён")
            self.conn_badge.set_fmt("neutral")
            self.devices.clear()
            self.device_label.setText("Планка не выбрана. Нажмите «Сканировать шину».")
            self.rswp_badge.setText("Не проверено")
            self.rswp_badge.set_fmt("neutral")
            self.rswp_label.setText("")

    def _disconnect(self) -> None:
        if self.client is not None:
            try:
                self.client.close()
            except Exception:
                pass
            self._log("Отключено.")
        self._set_client(None)
        self._update_controls()

    def close_device(self) -> None:
        if self.client is not None:
            try:
                self.client.close()
            except Exception:
                pass
            self.client = None
            self.session = None

    # ------------------------------------------------------------------ scan / identify
    def _scan(self) -> None:
        if self.session is None:
            return
        try:
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            addresses = self.session.scan()
            self.devices.clear()
            for a in addresses:
                info = self.session.identify(a)
                if info.probed:
                    self.devices[a] = info
            # заполняем список адресов только найденными, чтобы не выбрать пустой
            current_index = self.addr_combo.currentIndex()
            self.addr_combo.blockSignals(True)
            self.addr_combo.clear()
            for a in addresses:
                info = self.devices.get(a)
                suffix = ""
                if info:
                    if info.is_ddr5:
                        suffix = " · DDR5"
                    elif info.is_ddr4:
                        suffix = " · DDR4"
                    elif info.probed:
                        suffix = " · EEPROM"
                self.addr_combo.addItem(f"0x{a:02X} ({a}){suffix}", a)
            self.addr_combo.blockSignals(False)
            if not addresses:
                self.addr_combo.addItem("0x50 (80)", 0x50)
                self.device_label.setText("На шине I2C не найдено устройств 0x50–0x57. Проверьте подключение и питание планки.")
                self._log("Сканирование: устройств не найдено.")
            else:
                self.addr_combo.setCurrentIndex(0)
                self._on_address_changed()
                self._log("Найдены адреса: " + ", ".join(f"0x{a:02X}" for a in addresses))
            self._update_controls()
        except Exception as exc:
            self._log(f"Ошибка сканирования: {exc}")
            self.host.show_error("Ошибка сканирования шины", str(exc))
        finally:
            QApplication.restoreOverrideCursor()

    def _on_address_changed(self, *_args) -> None:
        a = self.address()
        info = self.devices.get(a)
        if info is not None:
            self._show_device_info(info)
        elif self.session is not None and self.client is not None:
            # после ручного выбора адреса — попробуем определить
            try:
                info = self.session.identify(a)
                if info.probed:
                    self.devices[a] = info
                self._show_device_info(info)
            except HardwareError:
                pass
        self._update_controls()

    def _show_device_info(self, info: DeviceInfo) -> None:
        if not info.probed:
            self.device_label.setText(f"По адресу 0x{info.address:02X} устройство не отвечает.")
        elif info.is_ddr5:
            self.device_label.setText(f"0x{info.address:02X}: DDR5 SPD5 Hub, {info.size or SPD_SIZE} байт · чтение/запись доступны.")
            self.read_info.setText("DDR5 SPD будет сохранён в папку readings и открыт в редакторе.")
        elif info.is_ddr4:
            self.device_label.setText(f"0x{info.address:02X}: DDR4 SPD, {info.size} байт. Редактор работает только с DDR5; чтение DDR4 не выполняется.")
        else:
            self.device_label.setText(f"0x{info.address:02X}: устройство отвечает, но тип SPD не DDR5/DDR4 (возможно PMIC).")

    def _identify_selected(self) -> None:
        if self.session is None:
            return
        try:
            info = self.session.identify(self.address())
            if info.probed:
                self.devices[info.address] = info
            self._show_device_info(info)
            self._log(f"Определение 0x{info.address:02X}: DDR5={info.is_ddr5}, DDR4={info.is_ddr4}, размер={info.size}")
        except Exception as exc:
            self.host.show_error("Ошибка определения планки", str(exc))
        self._update_controls()

    # ------------------------------------------------------------------ read / write
    def _read_to_file(self) -> None:
        if self.session is None:
            return
        a = self.address()
        try:
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            info = self.session.identify(a)
            if not info.is_ddr5:
                raise HardwareError(
                    "По выбранному адресу не обнаружен DDR5 SPD. Этот редактор поддерживает только DDR5 (1024 байта)."
                )
            self._log(f"Чтение DDR5 SPD с 0x{a:02X}…")
            data = self.session.read_spd(a, SPD_SIZE)
            # Проверить, что это действительно валидный DDR5 SPD
            SpdFile(data)
            folder = Path(self.host.data_dir) / "readings"
            folder.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
            path = folder / f"spd_0x{a:02X}_{stamp}.spd"
            path.write_bytes(data)
            self.last_read_path = path
            self._log(f"Прочитано {len(data)} байт → {path}")
            self.host.open_paths([str(path)])
            self.host.toast(f"SPD прочитан с планки: {path.name}", "success")
        except Exception as exc:
            self._log(f"Ошибка чтения: {exc}")
            self.host.show_error("Не удалось прочитать SPD", str(exc))
        finally:
            QApplication.restoreOverrideCursor()

    def _write_current(self) -> None:
        if self.session is None or self.client is None:
            return
        doc = self.host.current_doc
        if doc is None:
            return
        a = self.address()
        try:
            desired = bytes(doc.file.snapshot())
            info = self.session.identify(a)
            if not info.is_ddr5:
                raise HardwareError("По выбранному адресу не обнаружен DDR5 SPD.")
            self._log(f"Чтение текущего содержимого 0x{a:02X} для резервной копии…")
            current = self.session.read_spd(a, SPD_SIZE)
            changed = sum(1 for x, y in zip(current, desired) if x != y)
            pages = sum(1 for off in range(0, SPD_SIZE, 16) if current[off:off+16] != desired[off:off+16])
            if changed == 0:
                self._log("Содержимое планки уже совпадает с открытым файлом — запись не требуется.")
                self.host.toast("SPD на планке уже совпадает с файлом", "info")
                self.write_status.setText("Совпадает — запись не требуется.")
                return
            backup = save_hardware_backup(Path(self.host.backup_dir) / "hardware", a, current)
            self._log(f"Резервная копия перед записью: {backup}")
            dirty = " В файле есть несохранённые изменения — будут записаны именно они." if doc.dirty else ""
            crc = "" if doc.file.base_crc_ok else " Внимание: CRC JEDEC в файле неверен!"
            ok = ask_confirm(
                self,
                "Записать SPD в планку?",
                f"Файл «{doc.file_name}» будет записан в DDR5 SPD по адресу 0x{a:02X}.",
                detail=(
                    f"Изменится {changed} байт в {pages} страницах по 16 байт из 1024.{dirty}{crc}\n"
                    f"Резервная копия текущего содержимого: {backup}\n\n"
                    "Во время записи не отключайте Arduino и питание планки. Прерванная запись может повредить SPD."
                ),
                confirm_text="Записать в планку",
                danger=True,
            )
            if not ok:
                self._log("Запись отменена пользователем. Резервная копия сохранена.")
                return
            self.write_status.setText("Запись…")
            self._log(f"Запись {pages} страниц…")
            report: WriteReport = self.session.write_spd(a, desired, current=current)
            if report.verified:
                self.write_status.setText(f"Записано {report.bytes_written} байт в {report.pages_written} страницах · проверка чтением OK")
                self._log(f"Запись успешна: {report.changed_bytes} байт изменено, {report.pages_written} страниц; проверка чтением пройдена. Резервная копия: {backup}")
                self.host.toast("SPD записан в планку и проверен", "success")
            else:
                self.write_status.setText("Запись выполнена, но проверка чтением не совпала!")
                self._log(f"ПРОВЕРКА НЕ ПРОЙДЕНА после записи. Резервная копия: {backup}")
                self.host.show_error(
                    "Проверка записи не пройдена",
                    f"После записи содержимое планки не совпало с файлом. Резервная копия: {backup}\n"
                    "Не выключайте питание; попробуйте прочитать SPD заново и проверить защиту RSWP.",
                )
        except Exception as exc:
            self._log(f"Ошибка записи: {exc}")
            self.host.show_error("Не удалось записать SPD", str(exc))
            self.write_status.setText("Ошибка записи — см. журнал.")
        finally:
            self._update_controls()

    # ------------------------------------------------------------------ RSWP
    def _refresh_rswp(self) -> None:
        if self.client is None:
            return
        a = self.address()
        try:
            states = self.session.rswp_status(a) if self.session else []
            protected = [i for i, v in enumerate(states) if v]
            self._rswp_states = states
            self.rswp_badge.setText(f"Защищено блоков: {len(protected)}/16")
            self.rswp_badge.set_fmt("warning" if protected else "success")
            self.rswp_label.setText("Карта блоков 0–15: " + " ".join("■" if v else "□" for v in states))
            self._show_rswp_block_state()
            self._log(f"RSWP 0x{a:02X}: защищены блоки {protected if protected else 'нет'}")
        except Exception as exc:
            self._log(f"Ошибка чтения RSWP: {exc}")
            self.host.show_error("Не удалось прочитать статус RSWP", str(exc))

    def _show_rswp_block_state(self) -> None:
        states = getattr(self, "_rswp_states", None)
        if states is None:
            return
        b = int(self.rswp_block.value())
        if 0 <= b < len(states):
            self.rswp_label.setText(
                (self.rswp_label.text().split("\n")[0] if self.rswp_label.text() else "Карта блоков 0–15: ")
                + f"\nБлок {b} (смещение 0x{b*64:03X}–0x{b*64+63:03X}): {'ЗАЩИЩЁН' if states[b] else 'доступен для записи'}"
            )

    def _set_rswp(self) -> None:
        if self.client is None:
            return
        a = self.address()
        b = int(self.rswp_block.value())
        if not ask_confirm(
            self, "Включить RSWP блока?",
            f"Включить обратимую защиту от записи для блока {b} (64 байта) по адресу 0x{a:02X}?",
            detail="RSWP можно снять кнопкой «Снять всю RSWP», пока включён offline-режим SPD5 Hub. "
                   "После включения запись в этот блок будет невозможна до снятия защиты. Это не PSWP.",
            confirm_text="Включить RSWP", danger=False, icon_name="lock",
        ):
            return
        try:
            ok = self.client.rswp_set(a, b)
            self._log(f"RSWP set 0x{a:02X} блок {b}: {'OK' if ok else 'не удалось'}")
            if not ok:
                raise HardwareError("Прошивка не подтвердила установку RSWP. Возможно, SPD5 Hub не в offline-режиме или блок уже защищён.")
            self._refresh_rswp()
            self.host.toast(f"RSWP блока {b} включена", "success")
        except Exception as exc:
            self.host.show_error("Не удалось включить RSWP", str(exc))

    def _clear_rswp(self) -> None:
        if self.client is None:
            return
        a = self.address()
        if not ask_confirm(
            self, "Снять всю RSWP?",
            f"Снять обратимую защиту от записи для всех блоков DDR5 SPD по адресу 0x{a:02X}?",
            detail="Будут очищены регистры MR12/MR13 (только если SPD5 Hub находится в offline-режиме). "
                   "PSWP, если бы она была установлена, этим не снимается.",
            confirm_text="Снять RSWP", danger=False, icon_name="lock",
        ):
            return
        try:
            ok = self.client.rswp_clear(a)
            self._log(f"RSWP clear 0x{a:02X}: {'OK' if ok else 'не удалось'}")
            if not ok:
                raise HardwareError("Прошивка не подтвердила снятие RSWP (возможно, SPD5 Hub не в offline-режиме).")
            self._refresh_rswp()
            self.host.toast("Защита RSWP снята", "success")
        except Exception as exc:
            self.host.show_error("Не удалось снять RSWP", str(exc))

    # ------------------------------------------------------------------ firmware
    def _save_firmware(self) -> None:
        dest = QFileDialog.getExistingDirectory(self, "Выберите папку для исходников прошивки Arduino", self.host.last_dir)
        if not dest:
            return
        try:
            copied = export_firmware(dest)
            if not copied:
                raise HardwareError("Встроенные исходники прошивки не найдены в установке программы.")
            self._log(f"Исходники прошивки сохранены: {Path(dest) / 'SpdReaderWriter'} ({len(copied)} файлов)")
            self.host.toast(f"Прошивка Arduino сохранена в {Path(dest) / 'SpdReaderWriter'}", "success")
        except Exception as exc:
            self.host.show_error("Не удалось сохранить прошивку", str(exc))
