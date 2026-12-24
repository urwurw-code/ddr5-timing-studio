from __future__ import annotations

from pathlib import Path

import pytest

from ddr5studio.core.spd import SpdFile


ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "src" / "ddr5studio" / "assets" / "demo_ddr5_6800.spd"


def test_identification_setters_write_bytes_update_crc_and_rollback():
    d = SpdFile.from_file(DEMO)
    original = d.snapshot()
    before = {
        "spd": d.module_manufacturer_id,
        "dram": d.dram_manufacturer_id,
        "year": d.manufacture_year,
        "week": d.manufacture_week,
    }
    assert before["spd"] == "0B92" and before["dram"] == "80AD"
    assert before["year"] == 2024 and before["week"] == 34
    assert d.set_module_manufacturer_id("1a2b") == "1A2B"
    assert bytes(d.data[512:514]) == bytes.fromhex("1A2B")
    assert d.module_manufacturer_id == "1A2B" and d.base_crc_ok
    assert d.set_module_manufacturer_id("0xCAFE") == "CAFE"
    assert bytes(d.data[512:514]) == bytes.fromhex("CAFE")
    assert d.set_dram_manufacturer_id(" 9f 01 ") == "9F01"
    assert bytes(d.data[552:554]) == bytes.fromhex("9F01")
    assert d.dram_manufacturer_id == "9F01" and d.base_crc_ok
    assert d.set_manufacture_date(2026, 7) == "2026, неделя 07"
    assert d.manufacture_year == 2026 and d.manufacture_week == 7
    assert bytes(d.data[515:517]) == bytes([0x26, 0x07])
    assert d.base_crc_ok
    assert d.set_manufacture_date(2099, 53) == "2099, неделя 53"
    assert bytes(d.data[515:517]) == bytes([0x99, 0x53]) and d.base_crc_ok
    # Перед ошибками сохраняем снимок; невалидные значения не должны менять образ.
    good = d.snapshot()
    for bad in ("12", "123", "12345", "12G4", "GGGG", "", "0x12345"):
        with pytest.raises(ValueError):
            d.set_module_manufacturer_id(bad)
        assert d.snapshot() == good
    for bad in ("12", "ZZZZ", "12345", ""):
        with pytest.raises(ValueError):
            d.set_dram_manufacturer_id(bad)
        assert d.snapshot() == good
    for year, week in ((1999, 1), (2100, 1), (2024, 0), (2024, 54), (None, 1), (2024, "x")):
        with pytest.raises(ValueError):
            d.set_manufacture_date(year, week)
        assert d.snapshot() == good and d.base_crc_ok
    # restore возвращает исходные байты
    d.restore(original)
    assert d.module_manufacturer_id == before["spd"] and d.dram_manufacturer_id == before["dram"]
    assert d.manufacture_year == before["year"] and d.manufacture_week == before["week"]
    assert d.base_crc_ok and d.snapshot() == original


def _open_jedec(window, qapp):
    window.open_demo()
    qapp.processEvents()
    window._on_nav("jedec")
    qapp.processEvents()
    return window.jedec_page


def test_jedec_identity_edits_update_fields_crc_dirty_and_undo(window, qapp, tmp_path):
    jp = _open_jedec(window, qapp)
    doc = window.current_doc
    assert doc is not None and not doc.dirty
    assert {"part", "serial", "dram_id", "spd_mfr", "date"} <= set(jp.identity_edits)
    assert jp.identity_edits["dram_id"].text() == "80AD"
    assert jp.identity_edits["spd_mfr"].text() == "0B92"
    assert jp.identity_edits["date"].text() == "2024-34"
    assert "SPD · module vendor ID" in jp.identity_edits["spd_mfr"].toolTip()
    assert "DRAM manufacturer ID" in jp.identity_edits["dram_id"].toolTip()
    original = doc.file.snapshot()
    # Меняем DRAM manufacturer ID
    jp.identity_edits["dram_id"].setText("1a2b")
    jp.identity_edits["dram_id"].editingFinished.emit()
    qapp.processEvents()
    assert doc.file.dram_manufacturer_id == "1A2B" and doc.dirty and doc.file.base_crc_ok
    assert window.jedec_page.identity_edits["dram_id"].text() == "1A2B"
    assert any("DRAM manufacturer ID" in msg for _b, msg in doc.undo_stack)
    # Меняем SPD/module vendor ID (с префиксом 0x)
    jp = window.jedec_page
    jp.identity_edits["spd_mfr"].setText("0xCAFE")
    jp.identity_edits["spd_mfr"].editingFinished.emit()
    qapp.processEvents()
    assert doc.file.module_manufacturer_id == "CAFE" and doc.file.base_crc_ok
    assert window.jedec_page.identity_edits["spd_mfr"].text() == "CAFE"
    # Меняем дату выпуска в формате ГГГГ-НН
    jp = window.jedec_page
    jp.identity_edits["date"].setText("2026-07")
    jp.identity_edits["date"].editingFinished.emit()
    qapp.processEvents()
    assert doc.file.manufacture_year == 2026 and doc.file.manufacture_week == 7
    assert doc.file.manufacture_date == "2026, неделя 07" and doc.file.base_crc_ok
    assert window.jedec_page.identity_edits["date"].text() == "2026-07"
    # Альтернативный формат даты тоже принимается
    jp = window.jedec_page
    jp.identity_edits["date"].setText("2027, неделя 12")
    jp.identity_edits["date"].editingFinished.emit()
    qapp.processEvents()
    assert doc.file.manufacture_year == 2027 and doc.file.manufacture_week == 12
    # Невалидный ввод отклоняется, поле возвращается к значению из образа
    good_snapshot = doc.file.snapshot()
    for key, bad in (("dram_id", "ZZZZ"), ("spd_mfr", "12345"), ("date", "2027-99"), ("date", "ерунда")):
        jp = window.jedec_page
        jp.identity_edits[key].setText(bad)
        jp.identity_edits[key].editingFinished.emit()
        qapp.processEvents()
        assert doc.file.snapshot() == good_snapshot
        assert doc.file.base_crc_ok
        assert window.jedec_page.identity_edits[key].text() == {
            "dram_id": "1A2B", "spd_mfr": "CAFE", "date": "2027-12",
        }[key]
    # Отмена возвращает исходные идентификаторы и снимает dirty
    while doc.undo_stack:
        window.undo_current()
        qapp.processEvents()
    f = window.current_doc.file
    assert f.snapshot() == original and f.base_crc_ok
    assert f.module_manufacturer_id == "0B92" and f.dram_manufacturer_id == "80AD"
    assert f.manufacture_year == 2024 and f.manufacture_week == 34
    assert not window.current_doc.dirty


def test_welcome_layout_version_and_recent_text_fit(window, qapp, tmp_path):
    import ddr5studio
    from PySide6.QtWidgets import QLabel, QScrollArea, QPushButton

    welcome = window.welcome
    texts = [w.text() for w in welcome.findChildren(QLabel)]
    assert any(f"ВЕРСИЯ {ddr5studio.__version__}" in t for t in texts)
    assert not any("ВЕРСИЯ 2.0" in t for t in texts)
    # Приветственный экран прокручивается (недавние файлы не сжимают и не перекрывают текст)
    assert welcome.findChildren(QScrollArea)
    safety = [w for w in welcome.findChildren(QLabel) if "Основной редактор работает с файлами SPD" in w.text()]
    assert safety and safety[0].wordWrap() and safety[0].minimumHeight() >= 30
    feat_titles = [w for w in welcome.findChildren(QLabel) if w.text() and "Умный пересчёт" in w.text()]
    assert feat_titles
    card = feat_titles[0].parentWidget()
    assert card is not None and card.minimumHeight() >= 150
    # Длинный путь недавнего файла сокращается, полный путь остаётся в tooltip
    long_path = tmp_path / ("very_long_folder_name_" * 8) / ("super_long_spd_file_name_" * 5 + ".spd")
    short_path = tmp_path / "demo.spd"
    welcome.set_recent([str(short_path), str(long_path)])
    qapp.processEvents()
    buttons = [b for b in welcome.findChildren(QPushButton) if b.toolTip() in (str(short_path), str(long_path))]
    assert len(buttons) == 2
    long_btn = next(b for b in buttons if b.toolTip() == str(long_path))
    assert "…" in long_btn.text() and len(long_btn.text()) < len(str(long_path))
    assert welcome.recent_host.isVisible() and welcome.recent_layout.count() == 3

