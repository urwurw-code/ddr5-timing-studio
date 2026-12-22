"""Сделать актуальные снимки интерфейса для документации.

Запуск из корня проекта:
    python tools/capture_screenshots.py [папка]
"""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from ddr5studio.app import create_application  # noqa: E402
from ddr5studio.core.constants import SlotId  # noqa: E402
from ddr5studio.gui.dialogs import NewProfileDialog, TransferDialog  # noqa: E402
from ddr5studio.gui.main_window import MainWindow  # noqa: E402
from ddr5studio.gui.theme_dialog import ThemeEditorDialog, ThemeGalleryDialog  # noqa: E402


def main() -> int:
    out = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else ROOT / "docs" / "screenshots"
    out.mkdir(parents=True, exist_ok=True)
    runtime = ROOT / ".runtime_capture"
    shutil.rmtree(runtime, ignore_errors=True)
    app = create_application(["capture"])
    window = MainWindow(data_dir=runtime)
    window.show()
    app.processEvents()

    def pump(n: int = 4) -> None:
        for _ in range(n):
            app.processEvents()

    pump()
    window.grab().save(str(out / "00_welcome.png"))
    window.open_demo()
    pump(6)
    window.grab().save(str(out / "01_profiles.png"))
    window.profiles_page.speed_spin.setValue(6400)
    pump(6)
    window.grab().save(str(out / "02_autorecalc.png"))

    doc = window.current_doc
    assert doc is not None
    window._set_page("jedec")
    pump(4)
    window.grab().save(str(out / "04_jedec.png"))

    f = doc.file
    transfer = TransferDialog(window, [f], f, SlotId("xmp", 1), move=False)
    transfer.show()
    pump(5)
    transfer.grab().save(str(out / "05_transfer_dialog.png"))
    transfer.close()

    fresh = NewProfileDialog(window, f, SlotId("expo", 2))
    fresh.show()
    pump(5)
    fresh.grab().save(str(out / "06_new_profile_dialog.png"))
    fresh.close()

    window.export_all_profiles_to_db(f)
    pump(4)
    first = window.library.list_entries()[0]
    window.library.update(first.id, notes="Стабильно на 1.40 В · TM5 1usmus OK · нужен обдув")
    window.library_changed(first.id)
    window._set_page("library")
    pump(6)
    window._hide_toast()
    pump(2)
    window.grab().save(str(out / "03_library.png"))

    # Новая единая база полных образов SPD
    window._set_page("spd_library")
    pump(4)
    spd_page = window.spd_library_page
    if not spd_page.entries:
        spd_page._add_from_document()
        pump(4)
    entry = window.spd_library_page.entries[0]
    window.spd_library.update_metadata(
        entry.id,
        description="Демонстрационный Kingbank 24 Гбит · DDR5-6400 CL32",
        category="Kingbank",
        tags="24Gb, Kingbank, 6400, стабильно",
        notes="TM5 1usmus OK · VDD 1.40 В · нужен обдув\nОбраз сохранён из редактора DDR5 Timing Studio.",
    )
    window.spd_library_page.refresh(entry.id)
    pump(5)
    window._hide_toast()
    pump(2)
    window.grab().save(str(out / "11_spd_library.png"))

    gallery = ThemeGalleryDialog(window, window.theme_manager, "light_day")
    gallery.show()
    pump(5)
    gallery.grab().save(str(out / "07_themes.png"))
    base = window.theme_manager.get("light_day")
    editor = ThemeEditorDialog(gallery, window.theme_manager, base_theme=base)
    editor.name_edit.setText("Моя морская тема")
    editor.seeds.update({
        "bg": "#F0F8F8", "surface": "#FAFFFF", "accent": "#007C91", "text": "#102A32",
        "xmp": "#9A5B0B", "expo": "#B03060",
    })
    for key in list(editor.color_buttons):
        editor._paint_color_button(key)
    editor._refresh_preview()
    editor.show()
    pump(5)
    editor.grab().save(str(out / "08_custom_theme.png"))
    editor.close()
    gallery.close()

    window.set_theme("dark_ocean")
    pump(6)
    window._set_page("profiles")
    pump(4)
    window.grab().save(str(out / "09_profiles_dark.png"))
    window.set_theme("light_day")
    pump(4)
    window._set_page("hardware")
    pump(5)
    window.grab().save(str(out / "10_hardware.png"))

    for d in window.docs:
        d.saved_snapshot = d.file.snapshot()
    window.close()
    pump(2)
    shutil.rmtree(runtime, ignore_errors=True)
    print("Screenshots saved to", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
