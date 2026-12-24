from __future__ import annotations

from pathlib import Path

from ddr5studio.gui import spd_library_page as gui


ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "src" / "ddr5studio" / "assets" / "demo_ddr5_6800.spd"
FIXTURE = ROOT / "tests" / "fixtures" / "xmp_expo.spd"


def open_page(window, qapp):
    window._on_nav("spd_library")
    qapp.processEvents()
    return window.spd_library_page


def test_spd_library_add_from_document_edit_favorite_search_duplicate(window, qapp, tmp_path, monkeypatch):
    page = open_page(window, qapp)
    assert "spd_library" in window.nav_buttons and window.active_page == "spd_library"
    assert not page.add_from_doc_btn.isEnabled()
    assert page.empty_title.text() == "База SPD пока пуста"
    window.open_demo()
    qapp.processEvents()
    page = open_page(window, qapp)
    assert page.add_from_doc_btn.isEnabled()
    page._add_from_document()
    qapp.processEvents()
    assert len(page.entries) == 1 and page.selected_id is not None
    image = page.entries[0]
    assert image.name == "demo_ddr5_6800" and image.revision == 1 and image.category == "Редактор"
    assert image.xmp_count == 1 and image.expo_count == 1 and image.dram_density_gb == 24
    assert page.name_edit is not None and page.name_edit.text() == "demo_ddr5_6800"
    assert page.stat_total.value_label.text() == "1" and page.stat_revisions.value_label.text() == "1"
    # Редактирование метаданных
    page.name_edit.setText("Kingbank 24Gb · тест")
    page.description_edit.setText("Профиль 6400 CL32 после автопересчёта")
    page.category_edit.setText("Kingbank")
    page.tags_edit.setText("24Gb, Kingbank, 6400, 24gb")
    page.notes_edit.setPlainText("Строка 1\nСтрока 2: TM5 OK")
    assert page._apply_metadata() is True
    qapp.processEvents()
    image = page.entries[0]
    assert image.name == "Kingbank 24Gb · тест" and image.category == "Kingbank"
    assert image.description.startswith("Профиль 6400") and image.notes.endswith("TM5 OK")
    assert image.tags == ["24Gb", "Kingbank", "6400"] and image.revision == 1
    assert page.stat_total.value_label.text() == "1" and page.stat_revisions.value_label.text() == "1"
    # Избранное, фильтры и поиск
    page._toggle_favorite()
    qapp.processEvents()
    assert page.library.get(image.id).favorite is True
    assert "★" in page.table.item(0, 0).text()
    page.fav_combo.setCurrentIndex(page.fav_combo.findData(True))
    qapp.processEvents()
    assert len(page.entries) == 1
    page.fav_combo.setCurrentIndex(page.fav_combo.findData(False))
    qapp.processEvents()
    assert page.entries == [] and page.empty_title.text() == "Ничего не найдено"
    page.fav_combo.setCurrentIndex(0)
    page.search_edit.setText("TM5 OK")
    qapp.processEvents()
    assert len(page.entries) == 1
    page.search_edit.setText("нет такого")
    qapp.processEvents()
    assert page.entries == []
    page.search_edit.clear()
    page.category_combo.setCurrentIndex(page.category_combo.findData("Kingbank"))
    qapp.processEvents()
    assert len(page.entries) == 1
    page.tag_combo.setCurrentIndex(page.tag_combo.findData("6400"))
    qapp.processEvents()
    assert len(page.entries) == 1
    page.format_combo.setCurrentIndex(page.format_combo.findData("xmp"))
    qapp.processEvents()
    assert len(page.entries) == 1
    # Дублирование, переименование и защита от дубликата имени
    page.category_combo.setCurrentIndex(0)
    page.tag_combo.setCurrentIndex(0)
    page.format_combo.setCurrentIndex(0)
    qapp.processEvents()
    page._duplicate_entry()
    qapp.processEvents()
    assert len(page.entries) == 2
    copy_id = page.selected_id
    assert page.library.get(copy_id).name.endswith("— копия")
    page.name_edit.setText("Копия Kingbank")
    assert page._apply_metadata() is True
    assert page.library.get(copy_id).name == "Копия Kingbank"
    # Переименование в занятое имя запрещено
    original = next(x for x in page.library.list_images() if x.id != copy_id)
    page.table.selectRow(next(i for i, e in enumerate(page.entries) if e.id == copy_id))
    qapp.processEvents()
    page.name_edit.setText(original.name)
    errors: list[tuple[str, str]] = []
    monkeypatch.setattr(window, "show_error", lambda title, message: errors.append((title, message)))
    assert page._apply_metadata() is False
    assert errors and "уже существует" in errors[0][1]
    assert page.library.get(copy_id).name == "Копия Kingbank"
    # Сортировки доступны и не меняют количество
    for i in range(page.sort_combo.count()):
        page.sort_combo.setCurrentIndex(i)
        qapp.processEvents()
        assert len(page.entries) == 2


def test_spd_library_open_update_revision_restore_verify_export(window, qapp, tmp_path, monkeypatch):
    window.open_demo()
    qapp.processEvents()
    page = open_page(window, qapp)
    page._add_from_document()
    qapp.processEvents()
    image = page.entries[0]
    original = page.library.data(image.id)
    page._open_entry()
    qapp.processEvents()
    doc = window.current_doc
    assert doc is not None and doc.spd_image_id == image.id and doc.file.base_crc_ok
    assert doc.file.path is not None and doc.file.path.exists()
    assert doc.file.path.parent == window.data_dir / "spd_library" / "opened"
    assert doc.file.path.read_bytes() == original
    # Меняем открытый документ и сохраняем в запись → новая ревизия
    doc.file.set_part_number("DB REVISION TEST")
    window.refresh_all()
    qapp.processEvents()
    page = open_page(window, qapp)
    assert page.selected_id == image.id
    confirm_calls: list[tuple] = []
    monkeypatch.setattr(gui, "ask_confirm", lambda *a, **k: confirm_calls.append((a, k)) or True)
    page._update_from_document()
    qapp.processEvents()
    assert confirm_calls and "ревизия" in confirm_calls[0][1]["detail"].lower()
    updated = page.library.get(image.id)
    assert updated.revision == 2 and updated.part_number == "DB REVISION TEST"
    assert updated.name == image.name and updated.category == image.category
    hist = page.library.history(image.id)
    assert [h.revision for h in hist] == [2, 1]
    assert page.library.revision_data(hist[1].id) == original
    assert page.history_combo.count() == 2
    # Повторное обновление без изменений не создаёт ревизию
    page._update_from_document()
    assert page.library.get(image.id).revision == 2 and len(page.library.history(image.id)) == 2
    # Восстановление ревизии r1 → создаётся r3 с исходным содержимым
    idx_r1 = next(i for i in range(page.history_combo.count()) if page._history[i].revision == 1)
    page.history_combo.setCurrentIndex(idx_r1)
    page._restore_revision()
    qapp.processEvents()
    restored = page.library.get(image.id)
    assert restored.revision == 3 and restored.sha256 == image.sha256
    assert page.library.data(image.id) == original
    assert [h.revision for h in page.library.history(image.id)] == [3, 2, 1]
    # Проверка SHA/CRC
    page._verify_entry()
    assert "Проверка пройдена" in page.status_label.text()
    # Экспорт текущего образа и выбранной старой ревизии
    out_current = tmp_path / "exported_current.spd"
    monkeypatch.setattr(gui.QFileDialog, "getSaveFileName", lambda *a, **k: (str(out_current), "SPD"))
    page._export_entry()
    assert out_current.read_bytes() == original
    out_rev = tmp_path / "exported_rev2.spd"
    idx_r2 = next(i for i in range(page.history_combo.count()) if page._history[i].revision == 2)
    page.history_combo.setCurrentIndex(idx_r2)
    monkeypatch.setattr(gui.QFileDialog, "getSaveFileName", lambda *a, **k: (str(out_rev), "SPD"))
    page._export_revision()
    rev2_data = page.library.revision_data(page.history_combo.currentData())
    assert out_rev.read_bytes() == rev2_data and rev2_data != original


def test_spd_library_import_export_json_delete_batch_and_verify_window(window, qapp, tmp_path, monkeypatch):
    page = open_page(window, qapp)
    src = tmp_path / "src"
    src.mkdir()
    f1 = src / "one.spd"
    f1.write_bytes(DEMO.read_bytes())
    f2 = src / "two.bin"
    f2.write_bytes(FIXTURE.read_bytes())
    bad = src / "bad.spd"
    bad.write_bytes(b"not spd")
    # Импорт нескольких файлов из диалога
    monkeypatch.setattr(gui.QFileDialog, "getOpenFileNames", lambda *a, **k: ([str(f1), str(f2), str(bad)], "SPD"))
    errors: list[tuple[str, str]] = []
    monkeypatch.setattr(window, "show_error", lambda title, message: errors.append((title, message)))
    page._import_files()
    qapp.processEvents()
    assert len(page.entries) == 2 and errors and "bad.spd" in errors[0][1]
    assert {x.name for x in page.entries} == {"one", "two"}
    # Повторный импорт: дубликаты по содержимому пропускаются
    errors.clear()
    page._import_files()
    qapp.processEvents()
    assert len(page.entries) == 2 and errors and "bad.spd" in errors[0][1]
    assert "дубликатов пропущено: 2" in window.toast_text.text() or "Импортировано: 0" in window.toast_text.text()
    # Импорт папки: новый файл добавляется, дубликаты игнорируются
    f3 = src / "three.spd"
    f3.write_bytes((ROOT / "tests" / "fixtures" / "xmp_only.spd").read_bytes())
    bad.unlink()  # папка импортируется без заведомо битого файла
    errors.clear()
    monkeypatch.setattr(gui.QFileDialog, "getExistingDirectory", lambda *a, **k: str(src))
    page._import_folder()
    qapp.processEvents()
    assert len(page.entries) == 3 and not errors
    assert {x.name for x in page.entries} == {"one", "two", "three"}
    # Экспорт JSON всей базы и импорт в ту же базу (создаёт новые записи)
    jpath = tmp_path / "base.json"
    monkeypatch.setattr(gui.QFileDialog, "getSaveFileName", lambda *a, **k: (str(jpath), "JSON"))
    page._export_json()
    assert jpath.exists() and '"dataBase64"' in jpath.read_text(encoding="utf-8")
    monkeypatch.setattr(gui.QFileDialog, "getOpenFileName", lambda *a, **k: (str(jpath), "JSON"))
    page._import_json()
    qapp.processEvents()
    assert len(page.entries) == 6
    # Множественное выделение и batch-удаление с подтверждением
    page.search_edit.setText("three")
    qapp.processEvents()
    assert len(page.entries) == 2
    page.table.selectAll()
    qapp.processEvents()
    assert len(page._selected_ids()) == 2
    calls: list[tuple] = []
    monkeypatch.setattr(gui, "ask_confirm", lambda *a, **k: calls.append((a, k)) or True)
    page._delete_entries()
    qapp.processEvents()
    assert calls and "Удалить 2" in calls[0][0][2]
    assert len(page.library.list_images(search="three")) == 0 and page.library.counts()["total"] == 4
    # Очистка оставшихся записей для проверки пустого состояния
    page.search_edit.clear()
    qapp.processEvents()
    page.table.selectAll()
    qapp.processEvents()
    page._delete_entries()
    qapp.processEvents()
    assert page.library.counts()["total"] == 0 and page.empty_title.text() == "База SPD пока пуста"


def test_spd_library_theme_switch_keeps_database_entries(window, qapp, tmp_path):
    window.open_demo()
    page = open_page(window, qapp)
    page._add_from_document()
    qapp.processEvents()
    assert len(page.entries) == 1
    old_page = page
    assert window.set_theme("dark_ocean")
    qapp.processEvents()
    assert window.active_page == "spd_library"
    new_page = window.spd_library_page
    assert new_page is not old_page and len(new_page.entries) == 1
    assert new_page.entries[0].name == "demo_ddr5_6800"
    assert window.set_theme("light_day")
    qapp.processEvents()
    assert window.active_page == "spd_library" and len(window.spd_library_page.entries) == 1


def test_spd_detail_panel_does_not_clip_long_text_or_buttons(window, qapp, tmp_path):
    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QPushButton

    window.resize(1240, 760)
    window.open_demo()
    qapp.processEvents()
    page = open_page(window, qapp)
    page._add_from_document()
    qapp.processEvents()
    image = page.entries[0]
    long_dir = str(tmp_path / ("очень_длинная_папка_" * 8))
    page.library.update_metadata(
        image.id,
        name="1-Kingbank Technology Co Ltd " + "очень длинное имя " * 4,
        description="Очень длинное описание набора таймингов для проверки переноса текста в узкой карточке " * 3,
        category="Категория с очень длинным названием Kingbank 24Gb OEM",
        tags="24Gb, Kingbank, 6400, стабильно, длинный тег, ещё один тег",
    )
    # Ещё одна ревизия с длинным примечанием — строка истории не должна растягивать панель
    from ddr5studio.core.spd import SpdFile
    data = bytearray(page.library.data(image.id))
    data[100] ^= 0x22
    spd = SpdFile(bytes(data))
    spd.recalc_all_crcs()
    page.library.update_content(image.id, spd.snapshot(), change_note="Очень длинное примечание к ревизии " * 5)
    page.refresh(image.id)
    window.show()
    qapp.processEvents()
    qapp.processEvents()
    assert page.detail_panel.width() == 420
    assert page.detail_scroll.horizontalScrollBar().maximum() == 0
    host = page.detail_host
    widgets = [page.name_edit, page.description_edit, page.category_edit, page.tags_edit, page.notes_edit, page.history_combo]
    widgets += [b for b in host.findChildren(QPushButton) if b.parent() is host or b.parent() is not None]
    for w in widgets:
        if not w.isVisible():
            continue
        x = w.mapTo(host, QPoint(0, 0)).x()
        assert x >= 0, getattr(w, "text", lambda: "")()
        assert x + w.width() <= host.width() + 1, (type(w).__name__, getattr(w, "text", lambda: "")() if hasattr(w, "text") else "", x, w.width(), host.width())
    # Все поля ввода и кнопки должны иметь ненулевую ширину и помещаться по ширине viewport
    viewport_w = page.detail_scroll.viewport().width()
    for w in [page.name_edit, page.description_edit, page.category_edit, page.tags_edit, page.notes_edit, page.history_combo]:
        assert w.width() > 100 and w.width() <= viewport_w
