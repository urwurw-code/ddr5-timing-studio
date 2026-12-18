from __future__ import annotations

import json
from pathlib import Path

import pytest

from ddr5studio.core import MODE_PRESERVE_NS, SlotId, SpdFile, recalc_profile
from ddr5studio.core.library import ProfileLibrary, profile_fingerprint

ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "src" / "ddr5studio" / "assets" / "demo_ddr5_6800.spd"
FIXTURE = ROOT / "tests" / "fixtures" / "xmp_expo.spd"


def demo_profiles():
    d = SpdFile.from_file(DEMO)
    return d, d.get_profile(SlotId("xmp", 1)), d.get_profile(SlotId("expo", 1))


def test_library_add_counts_dedupe_and_persist(tmp_path):
    db = tmp_path / "library.db"
    lib = ProfileLibrary(db)
    assert lib.counts() == {"total": 0, "xmp": 0, "expo": 0}
    d, x, e = demo_profiles()
    x_entry, created_x = lib.add(x, source_file="demo.spd", source_slot="XMP 1", part_number="KB-24G", vendor="80AD")
    e_entry, created_e = lib.add(e.clone(), source_file="demo.spd", source_slot="EXPO 1", part_number="KB-24G", vendor="80AD")
    assert created_x and created_e and x_entry.id != e_entry.id
    assert lib.counts() == {"total": 2, "xmp": 1, "expo": 1}
    assert x_entry.name == "Lv1-6800C330"
    assert "EXPO 1" in e_entry.name and "6800" in e_entry.name and "CL 34" in e_entry.name
    assert x_entry.data_rate == 6800 and x_entry.cl_ticks == 34 and x_entry.vdd_mv == 1400
    assert x_entry.source_file == "demo.spd" and x_entry.part_number == "KB-24G"
    assert "80AD" in x_entry.notes
    # Дубликат по содержимому (даже с другим именем/слотом) не создаётся.
    x_renamed = x.clone()
    x_renamed.name = "Other name"
    again, created = lib.add(x_renamed)
    assert not created and again.id == x_entry.id and lib.counts()["total"] == 2
    # Сохранённый профиль полностью восстанавливается.
    restored = lib.get(x_entry.id).profile
    assert restored.timings == x.timings and restored.cl_mask == x.cl_mask and restored.name == x.name
    assert restored.vdd_mv == x.vdd_mv and restored.tck_ps == x.tck_ps
    assert restored.serialize() == x.serialize()
    # Повторное открытие БД видит записи.
    lib2 = ProfileLibrary(db)
    assert lib2.counts() == {"total": 2, "xmp": 1, "expo": 1}
    assert lib2.get(e_entry.id).format == "expo"


def test_fingerprint_ignores_name_slot_and_enabled_but_tracks_content():
    _, x, _ = demo_profiles()
    changed_name = x.clone()
    changed_name.name = "Renamed"
    changed_name.slot = SlotId("xmp", 3)
    changed_name.enabled = False
    assert profile_fingerprint(changed_name) == profile_fingerprint(x)
    changed_timing = x.clone()
    changed_timing.timings["tRCD"] += 1
    assert profile_fingerprint(changed_timing) != profile_fingerprint(x)
    changed_volt = x.clone()
    changed_volt.vdd_mv += 50
    assert profile_fingerprint(changed_volt) != profile_fingerprint(x)
    recalculated = recalc_profile(x, 6400, MODE_PRESERVE_NS).profile
    assert profile_fingerprint(recalculated) != profile_fingerprint(x)
    assert profile_fingerprint(recalculated) != profile_fingerprint(x.clone())
    # Два профиля одного содержимого, но разных форматов — не дубликаты.
    _, _, expo = demo_profiles()
    assert profile_fingerprint(x.clone()) != profile_fingerprint(expo.clone())


def test_library_filters_search_update_delete(tmp_path):
    lib = ProfileLibrary(tmp_path / "lib.db")
    d = SpdFile.from_file(FIXTURE)
    for p in d.profiles:
        lib.add(p, source_file="xmp_expo.spd", source_slot=p.slot.label)
    assert lib.counts() == {"total": 4, "xmp": 2, "expo": 2}
    xmp = lib.list_entries("xmp")
    expo = lib.list_entries("expo")
    assert [e.name for e in xmp] == ["TG-5600-40-40-84", "TG-6000-38-38-78"]
    assert all(e.format == "expo" for e in expo) and len(expo) == 2
    assert len(lib.list_entries(search="TG")) == 2
    assert len(lib.list_entries(search="6000")) == 2  # 6000 в имени/частоте XMP1 и EXPO1
    assert len(lib.list_entries(fmt="expo", search="5600")) == 1
    assert lib.list_entries(search="несуществующий-запрос") == []
    entry = xmp[0]
    updated = lib.update(entry.id, name="Мой профиль", notes="Стабильно на 1.4 В")
    assert updated.name == "Мой профиль" and updated.notes == "Стабильно на 1.4 В"
    assert lib.get(entry.id).name == "Мой профиль"
    assert lib.update(999999, name="x") is None
    assert lib.delete(entry.id) is True
    assert lib.delete(entry.id) is False
    assert lib.counts() == {"total": 3, "xmp": 1, "expo": 2}
    lib.clear()
    assert lib.counts()["total"] == 0 and lib.list_entries() == []


def test_library_export_import_json_roundtrip(tmp_path):
    lib = ProfileLibrary(tmp_path / "a.db")
    d = SpdFile.from_file(FIXTURE)
    for p in d.profiles:
        lib.add(p, source_file="xmp_expo.spd", source_slot=p.slot.label, part_number="UD5-6000")
    target = tmp_path / "profiles.json"
    lib.export_json(target)
    data = json.loads(target.read_text(encoding="utf-8"))
    assert data["count"] == 4 and len(data["profiles"]) == 4
    assert data["schema"] == "ddr5studio/library-export/2.0"
    assert {"xmp", "expo"} == {p["format"] for p in data["profiles"]}
    assert all("profile" in p and "timingsRaw" in p["profile"] for p in data["profiles"])
    other = ProfileLibrary(tmp_path / "b.db")
    added = other.import_json(target)
    assert added == 4 and other.counts() == {"total": 4, "xmp": 2, "expo": 2}
    names = {e.name for e in other.list_entries()}
    assert "TG-6000-38-38-78" in names
    assert all(e.part_number == "UD5-6000" for e in other.list_entries())
    # Повторный импорт идемпотентен.
    assert other.import_json(target) == 0 and other.counts()["total"] == 4
    restored = next(e for e in other.list_entries() if e.name == "TG-6000-38-38-78").profile
    original = d.get_profile(SlotId("xmp", 1))
    assert restored.timings == original.timings and restored.cl_mask == original.cl_mask
    # Битый/неизвестный элемент пропускается, остальные импортируются.
    bad = tmp_path / "bad.json"
    payload = json.loads(target.read_text(encoding="utf-8"))
    payload["profiles"].append({"name": "garbage"})
    bad.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    third = ProfileLibrary(tmp_path / "c.db")
    assert third.import_json(bad) == 4
    with pytest.raises(Exception):
        third.import_json(tmp_path / "does-not-exist.json")


def test_default_data_dir_is_next_to_exe_when_frozen(tmp_path, monkeypatch):
    import types

    import ddr5studio.core.library as lib

    exe_dir = tmp_path / "portable"
    exe_dir.mkdir()
    fake_exe = exe_dir / "DDR5TimingStudio.exe"
    monkeypatch.delenv("DDR5STUDIO_DATA_DIR", raising=False)
    # frozen=True и sys.executable указывает на наш EXE
    monkeypatch.setattr(lib, "sys", types.SimpleNamespace(frozen=True, executable=str(fake_exe)))
    data_dir = lib.default_data_dir()
    assert data_dir == exe_dir / "DDR5TimingStudio_Data"
    assert lib.default_db_path() == data_dir / "library.db"
    assert lib.default_backup_dir() == data_dir / "backups"
    # Явная переменная окружения имеет приоритет.
    override = tmp_path / "custom_data"
    monkeypatch.setenv("DDR5STUDIO_DATA_DIR", str(override))
    assert lib.default_data_dir() == override
    # Для исходников fallback остаётся системным каталогом.
    monkeypatch.delenv("DDR5STUDIO_DATA_DIR", raising=False)
    local = tmp_path / "LocalAppData"
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    monkeypatch.setattr(lib, "sys", types.SimpleNamespace(frozen=False, executable=str(fake_exe)))
    assert lib.default_data_dir() == local / "DDR5TimingStudio"
    # Если папку рядом с EXE создать нельзя, frozen-режим откатывается в LOCALAPPDATA.
    monkeypatch.setattr(lib, "DATA_DIR_NAME", "bad<>name")
    monkeypatch.setattr(lib, "sys", types.SimpleNamespace(frozen=True, executable=str(fake_exe)))
    assert lib.default_data_dir() == local / "DDR5TimingStudio"
