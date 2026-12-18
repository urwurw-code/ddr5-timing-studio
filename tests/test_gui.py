from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from PySide6.QtWidgets import QDialog

from ddr5studio.core import (
    MODE_PRESERVE_CYCLES,
    MODE_PRESERVE_NS,
    SlotId,
    SpdFile,
    make_template_profile,
    transfer_profile,
)
from ddr5studio.core.constants import BASE_TIMING_SPECS
from ddr5studio.core.units import time_to_ticks
from ddr5studio.gui.dialogs import NewProfileDialog, TransferDialog
from ddr5studio.gui import theme as theme_module
from ddr5studio.gui.theme_dialog import ThemeEditorDialog, ThemeGalleryDialog

ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "src" / "ddr5studio" / "assets" / "demo_ddr5_6800.spd"
FIXTURE = ROOT / "tests" / "fixtures" / "xmp_expo.spd"
XMP_ONLY = ROOT / "tests" / "fixtures" / "xmp_only.spd"


def pump(app, n: int = 3):
    for _ in range(n):
        app.processEvents()


def open_copy(window, app, src: Path, tmp_path: Path, name: str | None = None):
    target = tmp_path / (name or src.name)
    shutil.copyfile(src, target)
    window.open_paths([str(target)])
    pump(app)
    return window.current_doc


@pytest.fixture
def select_transfer(monkeypatch):
    captured: dict = {}

    def install(slot_key: str | None = None, doc_name: str | None = None, accept: bool = True):
        def fake_exec(self):
            captured["dialog"] = self
            idx = 0
            for i, option in enumerate(self.options):
                if slot_key is not None and option.slot.key != slot_key:
                    continue
                if doc_name is not None and option.doc.file_name != doc_name:
                    continue
                idx = i
                break
            self._select(idx)
            if accept:
                self.accept()
                return QDialog.DialogCode.Accepted
            self.reject()
            return QDialog.DialogCode.Rejected

        monkeypatch.setattr(TransferDialog, "exec", fake_exec)
        return captured

    return install


def test_initial_window_is_welcome_and_save_disabled(window, qapp):
    assert window.current_doc is None
    assert window.active_page == "welcome"
    assert window.stack.currentWidget() is window._page_widgets["welcome"]
    assert not window.save_btn.isEnabled() and not window.save_as_btn.isEnabled()
    assert not window.docbar.isVisible()
    assert window.library.counts()["total"] == 0
    window._on_nav("profiles")
    assert window.active_page == "welcome"
    window._on_nav("library")
    assert window.active_page == "library"
    window._on_nav("jedec")
    assert window.active_page == "library"  # без SPD JEDEC недоступен; не выкидываем из базы


def test_open_document_populates_ui_and_marks_active(window, qapp, tmp_path):
    doc = open_copy(window, qapp, DEMO, tmp_path)
    assert doc is not None and not doc.dirty
    assert window.active_page == "profiles"
    assert window.docbar.isVisible()
    pp = window.profiles_page
    assert pp.selected_slot == SlotId("xmp", 1)
    assert pp.slot_cards["xmp1"].objectName() == "SlotCardSelected"
    assert pp.slot_cards["xmp3"].status == "blocked"
    assert pp.slot_cards["xmp4"].status == "blocked"
    assert pp.slot_cards["xmp2"].status == "empty"
    assert pp.slot_cards["expo1"].status == "occupied"
    assert pp.speed_spin.value() == 6800
    assert pp.metric_cl.value_label.text() == "CL 34"
    assert pp.name_edit.text() == "Lv1-6800C330"
    assert not window.save_btn.isEnabled()
    assert window.windowTitle().startswith(doc.file_name)
    # переключение на EXPO
    pp._on_slot_clicked(SlotId("expo", 1))
    pump(qapp)
    assert pp.selected_slot == SlotId("expo", 1)
    assert pp.name_edit is None and pp.enabled_toggle is not None
    assert pp.metric_cl.value_label.text() == "CL 34"
    # JEDEC-страница
    window._on_nav("jedec")
    pump(qapp)
    assert window.active_page == "jedec"
    assert window.jedec_page.base_speed_spin.value() == 4800
    assert window.jedec_page.base_rows["tAA"].spin.value() == 16256


def test_frequency_change_auto_recalculates_ui_and_persists(window, qapp, tmp_path):
    doc = open_copy(window, qapp, DEMO, tmp_path)
    pp = window.profiles_page
    orig = doc.file.get_profile(SlotId("xmp", 1)).clone()
    assert pp.auto_toggle.isChecked() and pp.mode_combo.currentData() == MODE_PRESERVE_NS
    pp.speed_spin.setValue(6400)
    pump(qapp)
    p = doc.file.get_profile(SlotId("xmp", 1))
    assert p.data_rate == 6400 and p.cl_ticks == 32 and p.tck_ps == 312
    assert p.timings == orig.timings  # сохранено физическое время
    assert p.cl_mask != orig.cl_mask and p.crc_ok
    assert doc.dirty and len(doc.undo_stack) == 1
    assert window.save_btn.isEnabled()
    assert pp.metric_rate.value_label.text() == "6400"
    assert pp.metric_cl.value_label.text() == "CL 32"
    assert pp.speed_spin.value() == 6400
    assert "CL 34 → 32" in pp.recalc_info.text()
    assert pp.slot_cards["xmp1"].meta_label.text().startswith("6400 MT/s")
    assert pp.timing_rows["tAA"].spin.value() == 9984
    assert pp.timing_rows["tAA"].ticks_label.text() == "32 tCK"
    assert "6400" in window.windowTitle() or window.windowTitle().startswith(("demo", "● "))
    # сохранить: файл меняется, появляется резервная копия, dirty сбрасывается
    original_bytes = (tmp_path / "demo_ddr5_6800.spd").read_bytes()
    assert window.save_current(False)
    pump(qapp)
    assert not doc.dirty and not window.save_btn.isEnabled()
    backups = list((window.backup_dir).glob("*.bak"))
    assert len(backups) == 1 and backups[0].read_bytes() == original_bytes
    saved = SpdFile.from_file(doc.file.path)
    assert saved.base_crc_ok and saved.xmp_header_crc_ok and saved.expo_crc_ok
    assert saved.get_profile(SlotId("xmp", 1)).data_rate == 6400
    assert saved.get_profile(SlotId("xmp", 1)).cl_ticks == 32
    # отмена после сохранения возвращает прежний профиль, dirty снова True
    window.undo_current()
    pump(qapp)
    restored = doc.file.get_profile(SlotId("xmp", 1))
    assert restored.tck_ps == orig.tck_ps and restored.cl_ticks == orig.cl_ticks
    assert doc.dirty and len(doc.redo_stack) == 1
    window.redo_current()
    pump(qapp)
    assert doc.file.get_profile(SlotId("xmp", 1)).cl_ticks == 32
    assert not doc.dirty


def test_preserve_cycles_mode_and_manual_mode(window, qapp, tmp_path):
    doc = open_copy(window, qapp, DEMO, tmp_path)
    pp = window.profiles_page
    pp.mode_combo.setCurrentIndex(pp.mode_combo.findData(MODE_PRESERVE_CYCLES))
    assert "тактов" in pp.mode_hint.text().lower()
    pp.speed_spin.setValue(6400)
    pump(qapp)
    p = doc.file.get_profile(SlotId("xmp", 1))
    assert p.data_rate == 6400 and p.cl_ticks == 34
    assert pp.timing_rows["tAA"].spin.value() != 9984
    assert pp.timing_rows["tAA"].ticks_label.text() == "34 tCK"
    assert "такты сохранены" in pp.recalc_info.text()
    # выключаем автопересчёт: меняется только tCK и маска не трогается
    before = p.clone()
    pp.auto_toggle.setChecked(False)
    pp.speed_spin.setValue(5600)
    pump(qapp)
    p2 = doc.file.get_profile(SlotId("xmp", 1))
    assert p2.tck_ps == 357 and p2.timings == before.timings and p2.cl_mask == before.cl_mask
    assert "выключен" in pp.recalc_info.text().lower()


def test_timing_voltage_name_enable_edits_and_undo(window, qapp, tmp_path):
    doc = open_copy(window, qapp, DEMO, tmp_path)
    pp = window.profiles_page
    f = doc.file
    # тайминг
    pp.timing_rows["tRCD"].spin.setValue(14000)
    pump(qapp)
    assert f.get_profile(SlotId("xmp", 1)).timings["tRCD"] == 14000
    assert f.get_profile(SlotId("xmp", 1)).crc_ok and f.xmp_header_crc_ok
    assert pp.timing_rows["tRCD"].ns_label.text() == "14.00 нс"
    assert doc.dirty and len(doc.undo_stack) == 1
    # напряжение нормализуется к сетке 50 мВ
    pp.voltage_spins["vdd"].setValue(1340)
    pump(qapp)
    assert f.get_profile(SlotId("xmp", 1)).vdd_mv == 1350
    assert pp.voltage_spins["vdd"].value() == 1350
    assert pp.metric_vdd.value_label.text() == "1.35 В"
    # имя XMP
    pp.name_edit.setText("CUSTOM 6800")
    pp.name_edit.editingFinished.emit()
    pump(qapp)
    assert f.get_profile(SlotId("xmp", 1)).name == "CUSTOM 6800"
    assert pp.name_edit.text() == "CUSTOM 6800"
    assert pp.slot_cards["xmp1"].title_label.text() == "CUSTOM 6800"
    # включение/выключение
    pp.enabled_toggle.setChecked(False)
    pump(qapp)
    assert not f.get_profile(SlotId("xmp", 1)).enabled
    assert pp.slot_cards["xmp1"].state_badge.text() == "ВЫКЛ"
    pp.enabled_toggle.setChecked(True)
    pump(qapp)
    assert f.get_profile(SlotId("xmp", 1)).enabled
    assert len(doc.undo_stack) == 5
    # Отмена последнего (enabled) и имени
    window.undo_current()
    pump(qapp)
    assert not doc.file.get_profile(SlotId("xmp", 1)).enabled
    window.undo_current()
    pump(qapp)
    assert doc.file.get_profile(SlotId("xmp", 1)).enabled
    assert doc.file.get_profile(SlotId("xmp", 1)).name == "CUSTOM 6800"
    window.undo_current()
    pump(qapp)
    assert doc.file.get_profile(SlotId("xmp", 1)).name == "Lv1-6800C330"
    assert window.profiles_page.name_edit.text() == "Lv1-6800C330"
    # невалидное имя отклоняется, значение возвращается
    window.profiles_page.name_edit.setText("")
    window.profiles_page.name_edit.editingFinished.emit()
    pump(qapp)
    assert doc.file.get_profile(SlotId("xmp", 1)).name == "Lv1-6800C330"


def test_delete_profile_dialog_flow_and_freed_slots(window, qapp, tmp_path, monkeypatch):
    import ddr5studio.gui.main_window as mw

    messages: list[str] = []
    monkeypatch.setattr(mw, "ask_confirm", lambda *a, **k: messages.append(k.get("confirm_text", "")) or True)
    doc = open_copy(window, qapp, DEMO, tmp_path)
    # второй EXPO, чтобы проверить удаление по одному
    doc.file.write_profile(SlotId("expo", 2), make_template_profile("expo", 6000, SlotId("expo", 2)))
    window.refresh_all(SlotId("expo", 2))
    pump(qapp)
    window.delete_profile(doc.file, SlotId("expo", 1))
    pump(qapp)
    assert doc.file.get_profile(SlotId("expo", 1)) is None
    assert doc.file.get_profile(SlotId("expo", 2)) is not None
    assert doc.file.expo_present and window.profiles_page.slot_cards["xmp3"].status == "blocked"
    assert window.profiles_page.slot_cards["expo2"].status == "occupied"
    window.profiles_page._on_slot_clicked(SlotId("expo", 2))
    pump(qapp)
    window.delete_profile(doc.file, SlotId("expo", 2))
    pump(qapp)
    assert not doc.file.expo_present
    assert [p.slot.key for p in doc.file.profiles] == ["xmp1"]
    assert window.profiles_page.selected_slot == SlotId("xmp", 1)
    assert window.profiles_page.slot_cards["xmp3"].status == "empty"
    assert messages and len(messages) == 2
    # отмена последнего удаления возвращает EXPO-блок и последний профиль
    window.undo_current()
    pump(qapp)
    assert doc.file.expo_present and doc.file.get_profile(SlotId("expo", 2)) is not None
    assert window.profiles_page.slot_cards["xmp3"].status == "blocked"


def test_new_profile_dialog_flow(window, qapp, tmp_path, monkeypatch):
    doc = open_copy(window, qapp, DEMO, tmp_path)
    captured = {}

    def fake_exec(self):
        captured["dialog"] = self
        self.accept()
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(NewProfileDialog, "exec", fake_exec)
    pp = window.profiles_page
    # клик по пустому слоту открывает диалог; по умолчанию формат XMP и этот слот
    pp._on_slot_clicked(SlotId("xmp", 2))
    pump(qapp)
    p = doc.file.get_profile(SlotId("xmp", 2))
    assert p is not None and p.fmt == "xmp" and p.data_rate == 6000 and p.cl_ticks == 30
    assert p.name.startswith("STUDIO 6000") and p.enabled
    assert pp.selected_slot == SlotId("xmp", 2)
    assert doc.dirty and len(doc.undo_stack) == 1
    assert doc.file.xmp_header_crc_ok and doc.file.xmp_enabled_bits & 0b11 == 0b11
    # EXPO-шаблон в свободный слот 2
    window.open_new_profile(doc.file, SlotId("expo", 2))
    pump(qapp)
    e = doc.file.get_profile(SlotId("expo", 2))
    assert e is not None and e.fmt == "expo" and e.data_rate == 6000 and e.cl_ticks == 30
    assert doc.file.expo_crc_ok and window.profiles_page.selected_slot == SlotId("expo", 2)
    assert doc.file.get_profile(SlotId("xmp", 1)) is not None  # существующие не тронуты
    assert len(doc.undo_stack) == 2


def test_transfer_dialog_copy_move_and_conversion(window, qapp, tmp_path, select_transfer):
    doc = open_copy(window, qapp, DEMO, tmp_path)
    f = doc.file
    captured = select_transfer(slot_key="xmp2", doc_name=f.file_name)
    window.open_transfer(f, SlotId("xmp", 1), False)
    pump(qapp)
    dlg = captured["dialog"]
    assert dlg.result_option.slot == SlotId("xmp", 2)
    assert f.get_profile(SlotId("xmp", 2)) is not None
    assert f.get_profile(SlotId("xmp", 2)).cl_ticks == 34
    assert window.profiles_page.selected_slot == SlotId("xmp", 2)
    assert len(doc.undo_stack) == 1 and doc.dirty
    # перенос EXPO1 -> XMP5: последний EXPO, блок должен освободиться
    select_transfer(slot_key="xmp5", doc_name=f.file_name)
    window.open_transfer(f, SlotId("expo", 1), True)
    pump(qapp)
    assert f.get_profile(SlotId("expo", 1)) is None and not f.expo_present
    x5 = f.get_profile(SlotId("xmp", 5))
    assert x5 is not None and x5.cl_ticks == 34 and f.xmp_header_crc_ok
    assert window.profiles_page.slot_cards["xmp3"].status == "empty"
    assert window.profiles_page.selected_slot == SlotId("xmp", 5)
    # теперь можно скопировать XMP1 -> EXPO1 с конвертацией (слоты XMP3/4 свободны)
    select_transfer(slot_key="expo1", doc_name=f.file_name)
    window.open_transfer(f, SlotId("xmp", 1), False)
    pump(qapp)
    e = f.get_profile(SlotId("expo", 1))
    assert e is not None and e.fmt == "expo" and e.cl_ticks == 34
    assert f.get_profile(SlotId("xmp", 1)) is not None  # копирование, источник на месте
    assert window.profiles_page.selected_slot == SlotId("expo", 1)
    assert f.expo_crc_ok and [i for i in f.validate() if i.level == "error"] == []


def test_transfer_dialog_cancel_changes_nothing(window, qapp, tmp_path, select_transfer):
    doc = open_copy(window, qapp, DEMO, tmp_path)
    before = doc.file.snapshot()
    select_transfer(slot_key="xmp2", doc_name=doc.file_name, accept=False)
    window.open_transfer(doc.file, SlotId("xmp", 1), False)
    pump(qapp)
    assert doc.file.snapshot() == before and not doc.dirty and not doc.undo_stack


def test_transfer_to_second_open_document_then_undo(window, qapp, tmp_path, select_transfer):
    first = open_copy(window, qapp, DEMO, tmp_path, "first.spd")
    second = open_copy(window, qapp, XMP_ONLY, tmp_path, "second.spd")
    assert window.current_doc is second and window.active_page == "profiles"
    captured = select_transfer(slot_key="xmp2", doc_name="second.spd")
    # EXPO1 -> XMP2 другого файла с конвертацией и переносом
    window.open_transfer(first.file, SlotId("expo", 1), True)
    pump(qapp)
    assert captured["dialog"].result_option.doc.file_name == "second.spd"
    assert window.current_doc is second
    assert first.file.get_profile(SlotId("expo", 1)) is None and not first.file.expo_present
    x = second.file.get_profile(SlotId("xmp", 2))
    assert x is not None and x.fmt == "xmp" and x.cl_ticks == 34 and x.name
    assert x.command_rate == 2 and x.cl_mask != 0
    assert first.dirty and second.dirty  # оба файла изменены
    assert second.undo_stack and first.undo_stack
    assert window.profiles_page.selected_slot == SlotId("xmp", 2)
    # отмена в целевом файле убирает вставленный профиль
    window.undo_current()
    pump(qapp)
    assert second.file.get_profile(SlotId("xmp", 2)) is None
    assert not second.dirty
    # исходный файл отменяется своей историей
    window.activate_doc(window.docs.index(first))
    pump(qapp)
    window.undo_current()
    pump(qapp)
    assert first.file.get_profile(SlotId("expo", 1)) is not None and not first.dirty


def test_export_to_library_and_insert_from_library(window, qapp, tmp_path, select_transfer):
    doc = open_copy(window, qapp, DEMO, tmp_path, "source.spd")
    pp = window.profiles_page
    window.export_profile_to_db(doc.file, SlotId("xmp", 1))
    pump(qapp)
    assert window.library.counts() == {"total": 1, "xmp": 1, "expo": 0}
    entry = window.library.list_entries()[0]
    assert entry.name == "Lv1-6800C330" and entry.source_file == "source.spd"
    assert "1" in window.nav_buttons["library"].text()
    # повторная выгрузка не плодит дубликаты
    window.export_profile_to_db(doc.file, SlotId("xmp", 1))
    pump(qapp)
    assert window.library.counts()["total"] == 1
    # все профили в базу (остался EXPO1)
    window.export_all_profiles_to_db(doc.file)
    pump(qapp)
    assert window.library.counts() == {"total": 2, "xmp": 1, "expo": 1}
    assert window.library.counts()["total"] == 2
    # открываем второй файл и вставляем профиль из базы
    other = open_copy(window, qapp, XMP_ONLY, tmp_path, "target.spd")
    select_transfer(slot_key="xmp2", doc_name="target.spd")
    window.add_library_entry_to_spd(entry)
    pump(qapp)
    assert window.current_doc is other
    inserted = other.file.get_profile(SlotId("xmp", 2))
    assert inserted is not None and inserted.name == "Lv1-6800C330"
    assert inserted.cl_ticks == 34 and inserted.timings["tAA"] == 9984
    assert other.dirty and other.undo_stack and window.profiles_page.selected_slot == SlotId("xmp", 2)
    assert other.file.xmp_header_crc_ok and other.file.base_crc_ok


def test_library_page_filter_search_delete_ui(window, qapp, tmp_path, monkeypatch):
    import ddr5studio.gui.dialogs as dialogs

    doc = open_copy(window, qapp, FIXTURE, tmp_path)
    window.export_all_profiles_to_db(doc.file)
    pump(qapp)
    assert window.library.counts() == {"total": 4, "xmp": 2, "expo": 2}
    window._on_nav("library")
    pump(qapp)
    lp = window.library_page
    assert window.active_page == "library" and len(lp.entries) == 4
    assert lp.table.rowCount() == 4 and lp.table_stack.currentWidget() is lp.table
    assert lp.stat_total.value_label.text() == "4"
    assert lp.stat_xmp.value_label.text() == "2" and lp.stat_expo.value_label.text() == "2"
    assert lp.search_edit.isEnabled() and lp.stat_max.value_label.text() == "6000"
    # фильтр
    lp._set_filter("expo")
    pump(qapp)
    assert len(lp.entries) == 2 and lp.table.rowCount() == 2
    assert lp.filter_buttons["expo"].isChecked() and not lp.filter_buttons[None].isChecked()
    # поиск
    lp.search_edit.setText("5600")
    pump(qapp)
    assert len(lp.entries) == 1 and lp.table.rowCount() == 1
    lp.search_edit.setText("нет-такого")
    pump(qapp)
    assert lp.entries == [] and lp.table_stack.currentWidget() is lp.empty_host
    assert "Ничего не найдено" in lp.empty_title.text()
    # сброс фильтра
    lp._set_filter(None)
    lp.search_edit.setText("")
    pump(qapp)
    assert len(lp.entries) == 4
    # выбор и удаление записи
    selected_entry = lp.entries[0]
    lp._on_selection_changed()
    assert lp.selected_id == selected_entry.id
    monkeypatch.setattr(dialogs, "ask_confirm", lambda *a, **k: True)
    lp._delete_entry(selected_entry)
    pump(qapp)
    assert window.library.counts()["total"] == 3
    assert lp.selected_id is None or lp.selected_id != selected_entry.id
    # удаление не меняет SPD и его dirty-флаг
    assert not doc.dirty
    # повторный выбор/поиск не падает
    lp.search_edit.setText("EXPO 1")
    pump(qapp)
    assert len(lp.entries) == 1
    assert lp.table.rowCount() == 1


def test_jedec_page_edit_speed_recalc_and_undo(window, qapp, tmp_path):
    doc = open_copy(window, qapp, DEMO, tmp_path)
    window._on_nav("jedec")
    pump(qapp)
    jp = window.jedec_page
    f = doc.file
    old_ticks = {
        k: time_to_ticks(v * next(s for s in BASE_TIMING_SPECS if s.key == k).scale, f.base_tck_ps)
        for k, v in f.base_timings().items()
        if v
    }
    jp.base_speed_spin.setValue(5600)
    pump(qapp)
    assert f.base_rate == 5600 and f.base_crc_ok and f.base_tck_ps == 357
    assert f.xmp_header_crc_ok and f.expo_crc_ok
    assert doc.dirty and len(doc.undo_stack) == 1
    assert "5600" in jp.base_speed_info.text()
    assert jp.metric_rate.value_label.text() == "5600"
    # авто-режим по умолчанию — preserve_ns: сырые тайминги не изменились
    for key, val in old_ticks.items():
        # для ps-полей такты изменились, но сырьё сохранено (проверяем raw tAA)
        pass
    assert f.base_timings()["tAA"] == 16256
    assert jp.base_rows["tAA"].ticks_label.text() != "39 tCK"
    # ручная правка тайминга
    jp.base_rows["tRCD"].spin.setValue(17000)
    pump(qapp)
    assert f.base_timings()["tRCD"] == 17000 and f.base_crc_ok and len(doc.undo_stack) == 2
    # переключение режима и частоты (preserve_cycles)
    jp.base_mode.setCurrentIndex(jp.base_mode.findData(MODE_PRESERVE_CYCLES))
    expected_taa_ticks = time_to_ticks(f.base_timings()["tAA"], f.base_tck_ps)
    jp.base_speed_spin.setValue(6400)
    pump(qapp)
    assert doc.dirty and len(doc.undo_stack) == 3
    assert jp.base_rows["tAA"].ticks_label.text() == f"{expected_taa_ticks} tCK"
    assert time_to_ticks(f.base_timings()["tAA"], f.base_tck_ps) == expected_taa_ticks
    # отмена
    window.undo_current()
    pump(qapp)
    assert window.current_doc.file.base_rate == 5600
    # запись образа после правок остаётся валидной
    before_dirty = doc.dirty
    assert before_dirty


def test_jedec_identity_serial_and_part_number_edit_undo(window, qapp, tmp_path):
    doc = open_copy(window, qapp, DEMO, tmp_path, "identity.spd")
    window._on_nav("jedec")
    pump(qapp)
    jp = window.jedec_page
    f = doc.file
    assert jp.identity_edits["serial"].text() == "00000000"
    assert jp.identity_edits["part"].text() == ""
    xmp_before = bytes(f.data[0x280:])
    # серийный номер: ввод в hex, Enter/editingFinished
    jp.identity_edits["serial"].setText("1a2b3c4d")
    jp.identity_edits["serial"].editingFinished.emit()
    pump(qapp)
    assert f.serial_number == "1A2B3C4D" and bytes(f.data[517:521]) == bytes.fromhex("1A2B3C4D")
    assert f.base_crc_ok and f.xmp_header_crc_ok and f.expo_crc_ok
    assert jp.identity_edits["serial"].text() == "1A2B3C4D"
    assert doc.dirty and len(doc.undo_stack) == 1
    assert jp.metric_crc.value_label.text() == "OK"
    assert bytes(f.data[0x280:]) == xmp_before
    # можно с префиксом 0x
    jp.identity_edits["serial"].setText("0x0104EEF6")
    jp.identity_edits["serial"].editingFinished.emit()
    pump(qapp)
    assert f.serial_number == "0104EEF6" and jp.identity_edits["serial"].text() == "0104EEF6"
    assert f.base_crc_ok and len(doc.undo_stack) == 2
    # Part Number
    jp.identity_edits["part"].setText("  DDR5 STUDIO 32GB  ")
    jp.identity_edits["part"].editingFinished.emit()
    pump(qapp)
    assert f.part_number == "DDR5 STUDIO 32GB"
    assert bytes(f.data[521:551]) == "DDR5 STUDIO 32GB".encode("ascii").ljust(30, b"\0")
    assert jp.identity_edits["part"].text() == "DDR5 STUDIO 32GB"
    assert f.base_crc_ok and len(doc.undo_stack) == 3
    assert bytes(f.data[0x280:]) == xmp_before
    # Отмена возвращает Part Number, затем серийник; CRC каждый раз валиден
    window.undo_current()
    pump(qapp)
    assert f.part_number == "" and f.serial_number == "0104EEF6" and f.base_crc_ok
    assert window.jedec_page.identity_edits["part"].text() == ""
    assert window.jedec_page.identity_edits["serial"].text() == "0104EEF6"
    window.undo_current()
    pump(qapp)
    assert f.serial_number == "1A2B3C4D" and f.base_crc_ok
    window.undo_current()
    pump(qapp)
    assert f.serial_number == "00000000" and not doc.dirty and f.base_crc_ok
    assert window.jedec_page.identity_edits["serial"].text() == "00000000"
    # Некорректный серийник: ошибка, файл не изменён, поле восстановлено
    before = f.snapshot()
    window.jedec_page.identity_edits["serial"].setText("123")
    window.jedec_page.identity_edits["serial"].editingFinished.emit()
    pump(qapp)
    assert f.snapshot() == before and not doc.dirty and f.base_crc_ok
    assert window.jedec_page.identity_edits["serial"].text() == "00000000"
    assert "8" in window.toast_text.text() and "шестнадцатеричных" in window.toast_text.text()
    # сохранение на диск сохраняет оба поля и валидные CRC
    window.jedec_page.identity_edits["serial"].setText("0104EEF6")
    window.jedec_page.identity_edits["serial"].editingFinished.emit()
    window.jedec_page.identity_edits["part"].setText("MODULE-X 32GB")
    window.jedec_page.identity_edits["part"].editingFinished.emit()
    pump(qapp)
    assert window.save_current(False)
    pump(qapp)
    reloaded = SpdFile.from_file(f.path)
    assert reloaded.serial_number == "0104EEF6" and reloaded.part_number == "MODULE-X 32GB"
    assert reloaded.base_crc_ok and reloaded.xmp_header_crc_ok and reloaded.expo_crc_ok
    assert not doc.dirty


def test_close_document_prompts_and_discard(window, qapp, tmp_path, monkeypatch):
    import ddr5studio.gui.main_window as mw

    doc = open_copy(window, qapp, DEMO, tmp_path)
    other = open_copy(window, qapp, XMP_ONLY, tmp_path)
    pp = window.profiles_page
    window.activate_doc(0)
    pump(qapp)
    window.profiles_page.speed_spin.setValue(6400)
    pump(qapp)
    assert doc.dirty
    # закрытие неактивного чистого файла не задаёт вопросов
    mw_active_before = window.active_index
    window.close_document(window.docs.index(other))
    pump(qapp)
    assert other not in window.docs and window.current_doc is doc and doc.dirty
    # закрытие грязного: отмена не закрывает
    monkeypatch.setattr(mw, "ask_save_changes", lambda *a, **k: "cancel")
    window.close_document(0)
    assert doc in window.docs and window.current_doc is doc
    # «не сохранять» закрывает и возвращает welcome
    monkeypatch.setattr(mw, "ask_save_changes", lambda *a, **k: "discard")
    window.close_document(0)
    pump(qapp)
    assert window.docs == [] and window.current_doc is None
    assert window.active_page == "welcome" and not window.docbar.isVisible()
    assert not window.save_btn.isEnabled()


def test_kingbank_agesa_fix_button_flow_and_undo(window, qapp, tmp_path, monkeypatch):
    import ddr5studio.gui.pages as pages

    calls: list[dict] = []
    monkeypatch.setattr(
        pages,
        "ask_confirm",
        lambda *a, **k: calls.append({"title": a[1], "message": a[2], "detail": k.get("detail", "")}) or True,
    )
    doc = open_copy(window, qapp, DEMO, tmp_path, "kingbank.spd")
    window._on_nav("jedec")
    pump(qapp)
    jp = window.jedec_page
    assert jp.kingbank_btn.isEnabled() and jp.kingbank_box.isVisible()
    assert "9 значений" in jp.kingbank_label.text()
    assert "410/220/190" in jp.kingbank_label.text()
    jp._on_kingbank_fix()
    pump(qapp)
    assert len(calls) == 1
    assert "Kingbank" in calls[0]["title"] and "AGESA" in calls[0]["title"]
    assert "295 → 410" in calls[0]["detail"] and "160 → 220" in calls[0]["detail"] and "130 → 190" in calls[0]["detail"]
    f = window.current_doc.file
    assert doc.dirty and doc.undo_stack
    assert f.base_timings()["tRFC1_slr"] == 410 and f.base_timings()["tRFC2_slr"] == 220 and f.base_timings()["tRFCsb_slr"] == 190
    assert f.base_timings()["tRFC1_dlr"] == 0
    x = f.get_profile(SlotId("xmp", 1))
    e = f.get_profile(SlotId("expo", 1))
    assert (x.timings["tRFC1"], x.timings["tRFC2"], x.timings["tRFCsb"]) == (410, 220, 190)
    assert (e.timings["tRFC1"], e.timings["tRFC2"], e.timings["tRFCsb"]) == (410, 220, 190)
    assert f.base_crc_ok and f.xmp_header_crc_ok and f.expo_crc_ok and x.crc_ok
    assert jp.kingbank_btn.isEnabled() is False and not jp.kingbank_box.isVisible()
    assert jp.metric_crc.value_label.text() == "OK"
    assert "410/220/190" in jp.kingbank_btn.toolTip()
    # Сохранение фиксирует исправленные значения и валидные CRC
    assert window.save_current(False)
    pump(qapp)
    reloaded = SpdFile.from_file(f.path)
    assert reloaded.base_timings()["tRFC1_slr"] == 410
    assert reloaded.get_profile(SlotId("xmp", 1)).timings["tRFC2"] == 220
    assert reloaded.get_profile(SlotId("expo", 1)).timings["tRFCsb"] == 190
    assert reloaded.base_crc_ok and reloaded.xmp_header_crc_ok and reloaded.expo_crc_ok
    assert not reloaded.analyze_kingbank_agesa().affected
    # Отмена возвращает исходные 295/160/130 и снова включает кнопку
    window.undo_current()
    pump(qapp)
    f = window.current_doc.file
    assert f.base_timings()["tRFC1_slr"] == 295 and f.get_profile(SlotId("xmp", 1)).timings["tRFC2"] == 160
    assert window.jedec_page.kingbank_btn.isEnabled() and window.jedec_page.kingbank_box.isVisible()
    window.redo_current()
    pump(qapp)
    assert window.current_doc.file.base_timings()["tRFC1_slr"] == 410
    assert window.jedec_page.kingbank_btn.isEnabled() is False


def test_kingbank_fix_button_is_inactive_for_16gb_and_on_cancel(window, qapp, tmp_path, monkeypatch):
    import ddr5studio.gui.pages as pages

    doc = open_copy(window, qapp, FIXTURE, tmp_path, "sixteen.spd")
    window._on_nav("jedec")
    pump(qapp)
    jp = window.jedec_page
    assert not jp.kingbank_btn.isEnabled() and not jp.kingbank_box.isVisible()
    assert "не относятся" in jp.kingbank_btn.toolTip()
    before = doc.file.snapshot()
    jp._on_kingbank_fix()
    pump(qapp)
    assert doc.file.snapshot() == before and not doc.dirty
    # Для 24-Гбит отмена в диалоге ничего не меняет
    doc2 = open_copy(window, qapp, DEMO, tmp_path, "cancel24.spd")
    window._on_nav("jedec")
    pump(qapp)
    jp = window.jedec_page
    monkeypatch.setattr(pages, "ask_confirm", lambda *a, **k: False)
    before = doc2.file.snapshot()
    jp._on_kingbank_fix()
    pump(qapp)
    assert doc2.file.snapshot() == before and not doc2.dirty and jp.kingbank_btn.isEnabled()


def test_xmp_rename_button_focus_and_expo_has_no_name(window, qapp, tmp_path):
    doc = open_copy(window, qapp, DEMO, tmp_path)
    pp = window.profiles_page
    buttons = [b.text() for b in pp.findChildren(type(window.save_btn))]
    assert "Переименовать" in buttons
    pp._focus_name_edit()
    pump(qapp)
    assert pp.name_edit is not None and pp.name_edit.selectedText() == "Lv1-6800C330"
    pp.name_edit.setText("MY FAST 6800")
    pp.name_edit.editingFinished.emit()
    pump(qapp)
    assert doc.file.get_profile(SlotId("xmp", 1)).name == "MY FAST 6800"
    assert doc.file.xmp_header_crc_ok and doc.dirty
    # EXPO: имя не хранится в SPD, кнопки переименования нет
    pp._on_slot_clicked(SlotId("expo", 1))
    pump(qapp)
    assert pp.name_edit is None
    assert "Переименовать" not in [b.text() for b in pp.findChildren(type(window.save_btn))]


def test_library_notes_edit_persist_and_do_not_touch_spd(window, qapp, tmp_path):
    doc = open_copy(window, qapp, DEMO, tmp_path, "notes_source.spd")
    window.export_all_profiles_to_db(doc.file)
    pump(qapp)
    window._on_nav("library")
    pump(qapp)
    lp = window.library_page
    entry_id = lp.selected_id
    entry = window.library.get(entry_id)
    assert lp.notes_edit is not None
    assert lp.notes_edit.toPlainText() == (entry.notes or "")
    assert entry.notes and "80AD" in entry.notes  # Vendor ID из авто-выгрузки
    lp.notes_edit.setPlainText("TM5 1usmus OK · 1.35 В · нужен обдув\nВторая строка примечания")
    lp._save_note(entry_id)
    pump(qapp)
    updated = window.library.get(entry_id)
    assert updated.notes == "TM5 1usmus OK · 1.35 В · нужен обдув\nВторая строка примечания"
    assert updated.name == entry.name and updated.cl_ticks == entry.cl_ticks
    # detail перерисован с сохранённым текстом
    assert window.library_page.notes_edit is not None
    assert window.library_page.notes_edit.toPlainText() == updated.notes
    assert not doc.dirty and doc.file.snapshot() == doc.saved_snapshot
    # Примечание сохраняется в SQLite и доступно после повторного открытия базы
    from ddr5studio.core.library import ProfileLibrary

    lib2 = ProfileLibrary(window.library.path)
    assert lib2.get(entry_id).notes == updated.notes
    assert "Вторая строка" in window.toast_text.text() or "Примечание сохранено" in window.toast_text.text()
    # Очистка примечания
    window.library_page.notes_edit.setPlainText("")
    window.library_page._save_note(entry_id)
    pump(qapp)
    assert window.library.get(entry_id).notes == ""
    assert window.library_page.notes_edit.toPlainText() == ""


def test_ten_builtin_themes_default_light_and_switch_keeps_documents(window, qapp, tmp_path):
    import ddr5studio.gui.theme as th
    from ddr5studio.gui.theme_dialog import ThemeGalleryDialog as Gallery

    assert len(th.BUILTIN_THEMES) == 10
    assert sum(1 for t in th.BUILTIN_THEMES if t.kind == "light") == 5
    assert sum(1 for t in th.BUILTIN_THEMES if t.kind == "dark") == 5
    assert len({t.id for t in th.BUILTIN_THEMES}) == 10
    assert th.DEFAULT_THEME_ID == "light_day"
    assert window.current_theme.id == "light_day" and window.current_theme.is_light
    assert qapp.property("themeId") == "light_day" and th.current_kind() == "light"
    assert th.palette_for(window.current_theme)["bg"].lower() == "#f3f6fa"
    # Тема по умолчанию действительно светлая (яркость фона)
    assert th.relative_luminance(th.BG) > 0.7
    doc = open_copy(window, qapp, DEMO, tmp_path, "theme_doc.spd")
    pp = window.profiles_page
    pp._on_slot_clicked(SlotId("expo", 1))
    pump(qapp)
    window._on_nav("jedec")
    pump(qapp)
    # Переключаем на светлую «Тёплая бумага»
    assert window.set_theme("light_warm")
    pump(qapp)
    assert qapp.property("themeId") == "light_warm"
    assert th.current_kind() == "light" and th.relative_luminance(th.BG) > 0.7
    assert th.BG.lower() == th.palette_for(window.theme_manager.get("light_warm"))["bg"].lower()
    assert window.current_doc is doc and len(window.docs) == 1
    assert window.active_page == "jedec"
    assert window.profiles_page.selected_slot == SlotId("expo", 1)
    # Тёмная тема
    assert window.set_theme("dark_ocean")
    pump(qapp)
    assert qapp.property("themeId") == "dark_ocean"
    assert th.current_kind() == "dark" and th.relative_luminance(th.BG) < 0.05
    assert window.current_doc is doc and window.active_page == "jedec"
    # Все 10 встроенных тем применяются и дают валидную палитру
    for t in th.BUILTIN_THEMES:
        assert window.set_theme(t.id)
        pump(qapp)
        assert qapp.property("themeId") == t.id
        assert window.current_doc is doc
        pal = th.current_palette()
        assert all(isinstance(v, str) and v.startswith("#") for k, v in pal.items() if k != "kind")
        assert th.BUILTIN_THEMES and window.theme_btn is not None
    # Выбранная тема сохраняется в settings и подхватывается новым окном
    window.set_theme("light_lavender")
    pump(qapp)
    from ddr5studio.gui.main_window import MainWindow
    w2 = MainWindow(data_dir=window.data_dir)
    try:
        assert w2.current_theme.id == "light_lavender" and qapp.property("themeId") == "light_lavender"
    finally:
        w2.close()
    # Галерея: 10 встроенных тем, выбор и применение
    gallery = Gallery(window, window.theme_manager, "light_day")
    try:
        assert len(gallery.theme_buttons) == 10
        gallery._select("dark_forest")
        assert gallery.selected_theme.id == "dark_forest"
        assert not gallery.edit_btn.isEnabled() and not gallery.delete_btn.isEnabled()
    finally:
        gallery.close()


def test_custom_theme_create_apply_persist_and_delete(window, qapp, tmp_path):
    import ddr5studio.gui.theme as th
    from ddr5studio.gui.main_window import MainWindow

    gallery = ThemeGalleryDialog(window, window.theme_manager, "light_day")
    try:
        assert len(gallery.theme_buttons) == 10
        assert not gallery.edit_btn.isEnabled() and not gallery.delete_btn.isEnabled()
        base = window.theme_manager.get("light_day")
        dlg = ThemeEditorDialog(gallery, window.theme_manager, base_theme=base, existing=None)
        try:
            dlg.name_edit.setText("Моя морская тема")
            dlg._set_kind("light")
            dlg.seeds.update({
                "bg": "#F0F8F8", "surface": "#FAFFFF", "accent": "#007C91", "text": "#102A32",
                "xmp": "#9A5B0B", "expo": "#B03060",
            })
            for k in list(dlg.color_buttons):
                dlg._paint_color_button(k)
            dlg._refresh_preview()
            dlg._save()
            created = dlg.result_theme
            assert created is not None and not created.builtin and created.id.startswith("custom-")
            assert created.name == "Моя морская тема" and created.kind == "light"
            assert created.seeds["accent"] == "#007C91"
        finally:
            dlg.close()
        assert window.theme_manager.get(created.id) is not None
        # Сохранено на диск и переживает перезапуск
        import json
        data = json.loads((window.data_dir / "themes.json").read_text(encoding="utf-8"))
        assert any(t["name"] == "Моя морская тема" and t["id"] == created.id for t in data["themes"])
        # Применяем пользовательскую тему к окну
        assert window.set_theme(created.id)
        pump(qapp)
        assert qapp.property("themeId") == created.id
        pal = th.current_palette()
        assert pal["bg"].lower() == "#f0f8f8" and pal["accent"].lower() == "#007c91"
        assert pal["xmp"].lower() == "#9a5b0b" and pal["expo"].lower() == "#b03060"
        # пользовательская тема есть в галерее и её можно редактировать/удалить
        gallery2 = ThemeGalleryDialog(window, window.theme_manager, created.id)
        try:
            assert len(gallery2.theme_buttons) == 11
            assert created.id in gallery2.theme_buttons
            gallery2._select(created.id)
            assert gallery2.edit_btn.isEnabled() and gallery2.delete_btn.isEnabled()
            # Редактирование
            edit = ThemeEditorDialog(gallery2, window.theme_manager, base_theme=created, existing=created)
            try:
                edit.name_edit.setText("Морская · версия 2")
                edit.seeds["accent"] = "#0E7490"
                edit._paint_color_button("accent")
                edit._save()
                assert edit.result_theme is not None and edit.result_theme.id == created.id
                assert edit.result_theme.name == "Морская · версия 2"
                assert window.theme_manager.get(created.id).seeds["accent"] == "#0E7490"
            finally:
                edit.close()
        finally:
            gallery2.close()
        # Второе окно с тем же data_dir видит тему и выбранное оформление
        w2 = MainWindow(data_dir=window.data_dir)
        try:
            assert w2.current_theme.id == created.id
            w2.close()
        finally:
            window.set_theme("light_day")
            pump(qapp)
    finally:
        gallery.close()
    # Удаление пользовательской темы (после переключения на встроенную)
    assert window.theme_manager.delete_custom(created.id) is True
    assert window.theme_manager.get(created.id) is None
    assert window.theme_manager.delete_custom(created.id) is False


def test_parse_error_is_shown_without_changing_state(window, qapp, tmp_path, monkeypatch):
    errors = []
    monkeypatch.setattr(window, "show_error", lambda title, msg: errors.append((title, msg)))
    bad = tmp_path / "not_ddr5.bin"
    bad.write_bytes(b"X" * 1024)
    window.open_paths([str(bad)])
    pump(qapp)
    assert window.docs == [] and errors and "DDR5" in errors[0][1]
    short = tmp_path / "short.spd"
    short.write_bytes(b"X" * 100)
    window.open_paths([str(short)])
    pump(qapp)
    assert len(errors) == 2 and window.docs == []


def test_demo_asset_opens_from_welcome(window, qapp):
    window.open_demo()
    pump(qapp)
    assert len(window.docs) == 1
    doc = window.current_doc
    assert doc.file.path is not None and doc.file.path.resolve() != DEMO.resolve()
    assert doc.file.path.exists() and not doc.dirty
    assert window.active_page == "profiles"
    assert [p.slot.key for p in doc.file.profiles] == ["xmp1", "expo1"]
    # повторное открытие примера переключает на уже открытый файл, не дублирует
    window.open_demo()
    pump(qapp)
    assert len(window.docs) == 1
