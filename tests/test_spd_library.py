from __future__ import annotations

from pathlib import Path

import pytest

from ddr5studio.core.spd_library import SpdImageLibrary, SpdLibraryError
from ddr5studio.core.spd import SpdFile


ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "src" / "ddr5studio" / "assets" / "demo_ddr5_6800.spd"
FIXTURE = ROOT / "tests" / "fixtures" / "xmp_expo.spd"


def data() -> bytes:
    return DEMO.read_bytes()


def test_add_metadata_unique_names_and_counts(tmp_path):
    lib = SpdImageLibrary(tmp_path / "library.db")
    a = lib.add(data(), name="Kingbank 6400", tags="24Gb, Kingbank; 24gb", category="Kingbank", notes="заметка")
    assert a.id == 1 and a.name == "Kingbank 6400" and a.tags == ["24Gb", "Kingbank"]
    assert a.size == 1024 and len(a.sha256) == 64 and a.revision == 1
    assert a.base_rate == 4800 and a.dram_density_gb == 24 and a.xmp_count == 1 and a.expo_count == 1
    assert a.base_crc_ok and a.xmp_crc_ok and a.expo_crc_ok and a.crc_ok
    assert a.dram_vendor == "80AD" and a.spd_vendor == "0B92"
    assert lib.data(a.id) == data()
    b = lib.add(data(), name="Kingbank 6400")
    assert b.name == "Kingbank 6400 (2)" and b.id != a.id
    c = lib.add(data())  # имя по Part Number/умолчанию
    assert c.name and c.id == 3
    assert lib.counts()["total"] == 3 and lib.counts()["xmp"] == 3 and lib.counts()["expo"] == 3
    assert lib.history(a.id)[0].revision == 1 and lib.revision_data(lib.history(a.id)[0].id) == data()
    with pytest.raises(SpdLibraryError):
        lib.add(b"bad")
    with pytest.raises(SpdLibraryError):
        lib.add(data()[:512])


def test_metadata_edit_rename_favorite_categories_tags_duplicate(tmp_path):
    lib = SpdImageLibrary(tmp_path / "library.db")
    a = lib.add(data(), name="Alpha", description="old", category="Cat1", tags=["one", "two"])
    b = lib.add(FIXTURE.read_bytes(), name="Beta", category="Cat2", tags=["two", "three"])
    upd = lib.update_metadata(a.id, name="Alpha New", description="new desc", notes="многострочно\nзаметка", tags="x, y; x", category="Cat3", favorite=True)
    assert upd is not None and upd.name == "Alpha New" and upd.description == "new desc" and upd.notes == "многострочно\nзаметка"
    assert upd.tags == ["x", "y"] and upd.category == "Cat3" and upd.favorite is True
    assert lib.get(a.id).revision == 1  # метаданные не создают новую ревизию содержимого
    with pytest.raises(SpdLibraryError, match="уже существует"):
        lib.rename(a.id, "Beta")
    with pytest.raises(SpdLibraryError):
        lib.rename(a.id, "   ")
    assert lib.rename(a.id, "Alpha Renamed").name == "Alpha Renamed"
    fav = lib.set_favorite(a.id, False)
    assert fav is not None and fav.favorite is False
    assert lib.set_favorite(a.id).favorite is True
    dup = lib.duplicate(a.id)
    assert dup is not None and dup.name == "Alpha Renamed — копия" and dup.favorite is False
    assert dup.tags == ["x", "y"] and dup.notes == upd.notes and dup.data is None
    dup2 = lib.duplicate(a.id)
    assert dup2.name == "Alpha Renamed — копия (2)"
    custom = lib.duplicate(a.id, name="Моя копия", copy_favorite=True)
    assert custom.name == "Моя копия" and custom.favorite is True
    assert set(lib.categories()) == {"Cat2", "Cat3"}
    assert set(lib.all_tags()) == {"x", "y", "two", "three"}
    # Поиск по всем полям и фильтры
    assert "Alpha Renamed" in [x.name for x in lib.list_images("Renamed")]
    assert len(lib.list_images(favorite=True)) == 2
    assert [x.name for x in lib.list_images(category="Cat2")] == ["Beta"]
    assert {x.name for x in lib.list_images(tag="two")} == {"Beta"}
    assert {x.name for x in lib.list_images(has_expo=True)} == {"Alpha Renamed", "Alpha Renamed — копия", "Alpha Renamed — копия (2)", "Моя копия", "Beta"}
    names = [x.name for x in lib.list_images(sort="name")]
    assert names == sorted(names, key=str.casefold)
    assert lib.list_images(sort="name_desc")[0].name == max(names, key=str.casefold)


def test_content_revisions_restore_verify_and_metadata_preserved(tmp_path):
    lib = SpdImageLibrary(tmp_path / "library.db")
    original = data()
    a = lib.add(original, name="Revisions", tags="v", notes="meta")
    changed_data = bytearray(original)
    changed_data[100] ^= 0x5A
    changed_data[500] ^= 0x33
    # после изменения байтов пересчитываем CRC, чтобы образ оставался валидным для редактора
    spd = SpdFile(bytes(changed_data))
    spd.recalc_all_crcs()
    changed = bytes(spd.snapshot())
    assert changed != original
    updated, was_changed = lib.update_content(a.id, changed, notes="new note", change_note="Правка таймингов")
    assert updated is not None and was_changed is True and updated.revision == 2
    assert updated.sha256 != a.sha256 and updated.notes == "new note" and updated.name == "Revisions" and updated.tags == ["v"]
    hist = lib.history(a.id)
    assert [h.revision for h in hist] == [2, 1]
    assert lib.revision_data(hist[1].id) == original
    assert lib.revision_data(hist[0].id) == changed
    # одинаковое содержимое не создаёт ревизию, но метаданные можно менять
    same, was_changed = lib.update_content(a.id, changed, description="desc only", change_note="no change")
    assert same is not None and was_changed is False and same.revision == 2 and same.description == "desc only"
    assert len(lib.history(a.id)) == 2
    # восстановление старой ревизии создаёт новую ревизию с тем же содержимым
    restored = lib.restore_revision(a.id, hist[1].id)
    assert restored is not None and restored.revision == 3 and restored.sha256 == a.sha256
    assert lib.data(a.id) == original
    assert [h.revision for h in lib.history(a.id)] == [3, 2, 1]
    assert lib.verify(a.id).ok is True
    assert lib.verify(a.id).issues == []
    # Повреждение BLOB в БД обнаруживается проверкой
    with lib._db() as con:
        con.execute("UPDATE spd_images SET data = ? WHERE id = ?", (b"broken", a.id))
    res = lib.verify(a.id)
    assert res.ok is False and not res.sha_ok and not res.valid_spd and res.issues


def test_import_export_files_json_delete_and_clear(tmp_path):
    lib = SpdImageLibrary(tmp_path / "library.db")
    f1 = tmp_path / "folder" / "one.spd"
    f1.parent.mkdir()
    f1.write_bytes(data())
    f2 = tmp_path / "folder" / "two.bin"
    f2.write_bytes(FIXTURE.read_bytes())
    bad = tmp_path / "folder" / "bad.spd"
    bad.write_bytes(b"not spd")
    rep = lib.import_files([f1, f2, bad])
    assert rep.added == 2 and rep.duplicates == 0 and len(rep.errors) == 1 and "bad.spd" in rep.errors[0]
    assert {x.name for x in lib.list_images()} == {"one", "two"}
    rep2 = lib.import_files([f1])
    assert rep2.added == 0 and rep2.duplicates == 1
    # Экспорт файлов: небезопасные символы заменяются, конфликт имён разрешается
    a = lib.add(data(), name='имя: с/плохими*символами?')
    exported = lib.export_files([x.id for x in lib.list_images()], tmp_path / "export")
    assert len(exported) == 3 and all(p.exists() and len(p.read_bytes()) == 1024 for p in exported)
    assert all(":" not in p.name and "/" not in p.name and "*" not in p.name for p in exported)
    # JSON содержит полные BLOB-и и историю; импорт в новую базу пропускает дубликаты
    jpath = lib.export_json(tmp_path / "spd_library.json")
    raw = jpath.read_text(encoding="utf-8")
    assert '"dataBase64"' in raw and '"history"' in raw and "имя" in raw
    lib2 = SpdImageLibrary(tmp_path / "second.db")
    assert lib2.import_json(jpath) == 3
    assert len(lib2.list_images()) == 3 and lib2.data(lib2.list_images()[0].id) is not None
    assert lib2.import_json(jpath) == 3 and len(lib2.list_images()) == 6
    # Удаление пачкой и полная очистка
    ids = [x.id for x in lib.list_images()]
    assert lib.delete_many(ids[:2]) == 2 and len(lib.list_images()) == 1
    assert lib.delete(ids[-1]) is True and lib.counts()["total"] == 0
    assert lib.history(ids[-1]) == []
    lib.add(data(), name="For clear")
    lib.clear()
    assert lib.counts()["total"] == 0 and lib.counts()["revisions"] == 0
