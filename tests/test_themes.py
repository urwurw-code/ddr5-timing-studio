from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

import ddr5studio
from ddr5studio.gui import theme


def test_builtin_theme_catalogue_is_10_with_equal_light_dark_split():
    themes = theme.BUILTIN_THEMES
    assert len(themes) == 10
    assert len({t.id for t in themes}) == 10
    assert len({t.name for t in themes}) == 10
    assert sum(t.kind == "light" for t in themes) == 5
    assert sum(t.kind == "dark" for t in themes) == 5
    assert theme.DEFAULT_THEME_ID == "light_day"
    default = theme.BUILTIN_BY_ID[theme.DEFAULT_THEME_ID]
    assert default.kind == "light"
    pal = theme.palette_for(default)
    assert theme.relative_luminance(pal["bg"]) > 0.70
    assert theme.relative_luminance(pal["surface"]) > 0.80
    assert theme.relative_luminance(pal["text"]) < 0.08
    for t in themes:
        pal = theme.palette_for(t)
        assert set(theme.CUSTOM_SEED_KEYS) <= set(pal)
        assert set(theme.CUSTOM_SEED_KEYS) <= set(t.seeds)
        assert all(pal[k].startswith("#") and len(pal[k]) == 7 for k in pal if k != "kind")
        # Контраст текста к фону/поверхности достаточен для читаемости.
        ratio_text_bg = contrast_ratio(pal["text"], pal["bg"])
        ratio_text_surface = contrast_ratio(pal["text"], pal["surface"])
        assert ratio_text_bg >= 7.0, (t.id, ratio_text_bg)
        assert ratio_text_surface >= 7.0, (t.id, ratio_text_surface)
        # Цвет текста на акцентной кнопке читаем.
        ratio_on_accent = contrast_ratio(pal["accent_text"], pal["accent"])
        assert ratio_on_accent >= 3.0, (t.id, ratio_on_accent)
        if t.kind == "dark":
            assert theme.relative_luminance(pal["bg"]) < 0.08
        else:
            assert theme.relative_luminance(pal["bg"]) > 0.65


def contrast_ratio(fg: str, bg: str) -> float:
    a, b = theme.relative_luminance(fg), theme.relative_luminance(bg)
    hi, lo = max(a, b), min(a, b)
    return (hi + 0.05) / (lo + 0.05)


def test_palette_derivation_and_color_helpers():
    assert theme.normalize_hex("#abc") == "#AABBCC"
    assert theme.normalize_hex("not-a-color", "#123456") == "#123456"
    assert theme.mix("#000000", "#FFFFFF", 0.5) == "#808080"
    assert theme.mix("#102030", "#FF0000", 0.0) == "#102030"
    assert theme.mix("#102030", "#FF0000", 1.0) == "#FF0000"
    assert theme.contrast_text("#FFFFFF") == "#10231F"
    assert theme.contrast_text("#000000") == "#FFFFFF"
    light = theme.palette_for(theme.BUILTIN_BY_ID["light_day"])
    dark = theme.palette_for(theme.BUILTIN_BY_ID["dark_ocean"])
    assert light["bg"] != dark["bg"] and light["surface"] != dark["surface"]
    assert light["accent_text"] == "#FFFFFF"  # тёмный бирюзовый → белый текст
    assert theme.relative_luminance(light["surface"]) > theme.relative_luminance(light["bg"]) - 0.05
    assert theme.relative_luminance(dark["surface"]) > theme.relative_luminance(dark["bg"])
    # акцентный soft-фон в светлой теме светлый, в тёмной — тёмный
    assert theme.relative_luminance(light["accent_soft"]) > 0.55
    assert theme.relative_luminance(dark["accent_soft"]) < 0.25


def test_qss_generated_for_all_themes_has_no_unexpanded_tokens(tmp_path):
    for t in theme.BUILTIN_THEMES:
        qss = theme.build_qss(t)
        assert "$" not in qss
        assert "undefined" not in qss.lower()
        assert "QPushButton#ThemeCardButton" in qss and "QPlainTextEdit" in qss
        assert theme.palette_for(t)["bg"] in qss
    # В светлых темах стрелки спинбокса — отдельные тёмные SVG.
    assert "chevron-up-light.svg" in theme.build_qss(theme.BUILTIN_BY_ID["light_day"])
    assert "chevron-up-light.svg" not in theme.build_qss(theme.BUILTIN_BY_ID["dark_ocean"])


def test_theme_manager_custom_persistence_update_delete(tmp_path):
    manager = theme.ThemeManager(tmp_path / "data")
    assert len(manager.all()) == 10 and manager.custom == []
    assert manager.default().id == "light_day"
    base = manager.get("light_ice")
    custom = manager.new_theme_from(base, kind="light")
    assert custom.id.startswith("custom-") and custom.builtin is False
    custom.seeds["accent"] = "#123456"
    saved = manager.save_custom(theme.Theme(custom.id, "Моя тема", "light", dict(custom.seeds), builtin=False))
    assert saved.id == custom.id and manager.get(saved.id).name == "Моя тема"
    assert len(manager.all()) == 11
    raw = json.loads((tmp_path / "data" / "themes.json").read_text(encoding="utf-8"))
    assert raw["themes"][0]["name"] == "Моя тема" and raw["themes"][0]["seeds"]["accent"] == "#123456"
    # Перезагрузка из файла
    manager2 = theme.ThemeManager(tmp_path / "data")
    assert len(manager2.custom) == 1 and manager2.get(saved.id).seeds["accent"] == "#123456"
    # Редактирование (тот же id) не добавляет дубликат
    saved2 = manager2.save_custom(theme.Theme(custom.id, "Моя тема v2", "dark", dict(custom.seeds), builtin=False))
    assert len(manager2.custom) == 1 and manager2.get(custom.id).name == "Моя тема v2" and manager2.get(custom.id).kind == "dark"
    # Удаление и защита встроенных тем
    assert manager2.delete_custom(custom.id) is True
    assert manager2.get(custom.id) is None and manager2.delete_custom(custom.id) is False
    with pytest.raises(ValueError):
        manager2.save_custom(base)
    # Повреждённый файл не роняет приложение
    (tmp_path / "data" / "themes.json").write_text("{broken json", encoding="utf-8")
    manager3 = theme.ThemeManager(tmp_path / "data")
    assert manager3.custom == [] and len(manager3.all()) == 10


def test_version_is_2_3_and_matches_version_file():
    root = Path(__file__).resolve().parents[1]
    assert ddr5studio.__version__ == "2.3"
    assert (root / "VERSION").read_text(encoding="utf-8").strip() == "2.3"
    sys.path.insert(0, str(root / "tools"))
    import versioning
    assert versioning.current() == ddr5studio.__version__
    assert versioning.parse("2.3") == (2, 3)
    assert versioning.parse("2.10") == (2, 10)
    assert versioning.parse("3.0") == (3, 0)
    with pytest.raises(ValueError):
        versioning.parse("2.3.0")
    with pytest.raises(ValueError):
        versioning.parse("2")


def test_versioning_auto_bumps_minor_after_successful_build(tmp_path, monkeypatch):
    root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(root / "tools"))
    import versioning

    (tmp_path / "src" / "ddr5studio").mkdir(parents=True)
    (tmp_path / "tools").mkdir()
    (tmp_path / "VERSION").write_text("2.3\n", encoding="utf-8")
    (tmp_path / "src" / "ddr5studio" / "__init__.py").write_text('__version__ = "2.3"\n', encoding="utf-8")
    (tmp_path / "tools" / "version_info.txt").write_text(
        "filevers=(2, 3, 0, 0), prodvers=(2, 3, 0, 0)\n"
        "StringStruct('FileVersion', '2.3')\n"
        "StringStruct('ProductVersion', '2.3')\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(versioning, "ROOT", tmp_path)
    monkeypatch.setattr(versioning, "VERSION_FILE", tmp_path / "VERSION")
    monkeypatch.setattr(versioning, "INIT_FILE", tmp_path / "src" / "ddr5studio" / "__init__.py")
    monkeypatch.setattr(versioning, "STATE_FILE", tmp_path / "tools" / "version_state.json")
    monkeypatch.setattr(versioning, "VERSION_INFO", tmp_path / "tools" / "version_info.txt")
    # Первая сборка использует 2.3 как есть.
    assert versioning.begin_build() == "2.3"
    assert versioning.current() == "2.3"
    versioning.finish_build("2.3")
    # Следующая сборка автоматически получает 2.4 и синхронизирует метаданные.
    assert versioning.begin_build() == "2.4"
    assert versioning.current() == "2.4"
    assert '__version__ = "2.4"' in versioning.INIT_FILE.read_text(encoding="utf-8")
    info = versioning.VERSION_INFO.read_text(encoding="utf-8")
    assert "filevers=(2, 4, 0, 0)" in info and "'FileVersion', '2.4'" in info
    # Без finish-build та же версия не увеличивается повторно.
    assert versioning.begin_build() == "2.4"
    versioning.finish_build("2.4")
    assert versioning.begin_build() == "2.5"
    # Переход 2.9 → 2.10 не перескакивает на major=3.
    versioning._write_version("2.9")
    assert versioning.bump_minor() == "2.10"
    # 3.0 возможна только явной командой set, не автоинкрементом.
    versioning._write_version("3.0")
    assert versioning.parse("3.0") == (3, 0)
