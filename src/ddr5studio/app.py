"""Точка входа приложения DDR5 Timing Studio."""
from __future__ import annotations

import argparse
import json
import os
import sys
import traceback
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QIcon
from PySide6.QtWidgets import QApplication, QMessageBox

from . import APP_NAME, __version__
from .core import SpdFile
from .gui import theme
from .gui.main_window import MainWindow


def create_application(argv: list[str] | None = None) -> QApplication:
    app = QApplication.instance() or QApplication(argv if argv is not None else sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(__version__)
    app.setOrganizationName("DDR5TimingStudio")
    app.setStyle("Fusion")
    app.setFont(QFont("Segoe UI", 10))
    theme.apply_theme(app, theme.BUILTIN_BY_ID[theme.DEFAULT_THEME_ID])
    icon_path = theme.ASSETS_DIR / "logo.ico"
    if icon_path.exists():
        app.setWindowIcon(QIcon(str(icon_path)))
    return app


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="DDR5 Timing Studio — редактор SPD, XMP 3.0 и AMD EXPO.")
    parser.add_argument("files", nargs="*", help="Дампы DDR5 SPD (.spd/.bin), которые открыть при запуске.")
    parser.add_argument(
        "--data-dir",
        default=None,
        help="Каталог для базы профилей, резервных копий и настроек (по умолчанию рядом с EXE — папка DDR5TimingStudio_Data).",
    )
    parser.add_argument("--version", action="version", version=f"{APP_NAME} {__version__}")
    parser.add_argument(
        "--self-test",
        metavar="REPORT_JSON",
        default=None,
        help=argparse.SUPPRESS,
    )
    return parser


def run_self_test(window: MainWindow, report_path: str) -> int:
    """Встроенная дымовая проверка собранного EXE на реальной платформе Windows."""
    import traceback

    app = QApplication.instance()
    report: dict = {"app": APP_NAME, "version": __version__, "passed": False}
    report_file = Path(report_path).expanduser().resolve()
    report_file.parent.mkdir(parents=True, exist_ok=True)
    try:
        window.open_demo()
        for _ in range(4):
            app.processEvents()
        doc = window.current_doc
        assert doc is not None and doc.file.path is not None and doc.file.path.exists()
        report["opened"] = str(doc.file.path)
        report["profiles"] = [(p.slot.key, p.data_rate, p.cl_ticks) for p in doc.file.profiles]
        report["display"] = {
            "platform": app.platformName(),
            "logicalDpi": window.logicalDpiY() if hasattr(window, "logicalDpiY") else None,
            "screen": [window.screen().size().width(), window.screen().size().height()] if window.screen() else None,
        }
        assert app.property("themeId") == "light_day"
        from .gui import theme as _theme

        assert _theme.current_kind() == "light" and _theme.relative_luminance(_theme.BG) > 0.7
        report["theme"] = str(app.property("themeId"))
        from .core.spdrw import UpstreamBridge, bridge_path

        assert bridge_path().exists()
        bridge_rc, bridge_out, _tokens = UpstreamBridge()._run(["help"], timeout=30)
        assert bridge_rc == 0 and any("SpdRwBridge:" in line for line in bridge_out)
        report["hardwareBridge"] = {"present": True, "upstreamCoreRuns": True}
        window.grab().save(str(report_file.parent / "selftest_profiles_before.png"))
        page = window.profiles_page
        assert page.speed_spin is not None and page.auto_toggle.isChecked()
        page.speed_spin.setValue(6400)
        for _ in range(4):
            app.processEvents()
        prof = doc.file.get_profile(page.selected_slot)
        assert prof is not None and prof.data_rate == 6400 and prof.cl_ticks == 32
        assert doc.dirty and doc.undo_stack
        window.grab().save(str(report_file.parent / "selftest_profiles_after_recalc.png"))
        report["recalc"] = {"rate": prof.data_rate, "cl": prof.cl_ticks, "tCK": prof.tck_ps, "dirty": doc.dirty}
        # Идентификация модуля: серийный номер и Part Number меняются с пересчётом CRC JEDEC.
        window._set_page("jedec")
        for _ in range(3):
            app.processEvents()
        jp = window.jedec_page
        xmp_region_before = bytes(doc.file.data[0x280:])
        jp.identity_edits["serial"].setText("0104EEF6")
        jp.identity_edits["serial"].editingFinished.emit()
        jp.identity_edits["part"].setText("DDR5 STUDIO SELFTEST")
        jp.identity_edits["part"].editingFinished.emit()
        for _ in range(3):
            app.processEvents()
        assert doc.file.serial_number == "0104EEF6"
        assert doc.file.part_number == "DDR5 STUDIO SELFTEST"
        assert bytes(doc.file.data[517:521]) == bytes.fromhex("0104EEF6")
        assert doc.file.base_crc_ok and doc.file.xmp_header_crc_ok and doc.file.expo_crc_ok
        assert bytes(doc.file.data[0x280:]) == xmp_region_before
        window._hide_toast()
        window.grab().save(str(report_file.parent / "selftest_identity.png"))
        report["identity"] = {
            "serial": doc.file.serial_number,
            "partNumber": doc.file.part_number,
            "baseCrcValid": doc.file.base_crc_ok,
        }
        # Kingbank/AGESA: проверяем обнаружение и исправление 9 заниженных tRFC.
        kb_before = doc.file.analyze_kingbank_agesa()
        assert kb_before.affected and len(kb_before.changes) == 9 and jp.kingbank_btn.isEnabled()
        kb_result = doc.file.fix_kingbank_agesa()
        assert kb_result.applied and len(kb_result.changes) == 9
        assert doc.file.base_timings()["tRFC1_slr"] == 410
        assert doc.file.get_profile(page.selected_slot).timings["tRFC2"] == 220
        window.refresh_all(page.selected_slot)
        for _ in range(3):
            app.processEvents()
        assert not window.jedec_page.kingbank_btn.isEnabled()
        assert doc.file.base_crc_ok and doc.file.xmp_header_crc_ok and doc.file.expo_crc_ok
        report["kingbankAgesa"] = {
            "changes": len(kb_result.changes),
            "tRFC1": doc.file.base_timings()["tRFC1_slr"],
            "tRFC2": doc.file.get_profile(page.selected_slot).timings["tRFC2"],
            "tRFCsb": doc.file.get_profile(page.selected_slot).timings["tRFCsb"],
            "crcValid": True,
        }
        window._set_page("profiles")
        for _ in range(3):
            app.processEvents()
        window.export_all_profiles_to_db(doc.file)
        for _ in range(3):
            app.processEvents()
        counts = window.library.counts()
        assert counts["total"] >= 2
        window._set_page("library")
        for _ in range(4):
            app.processEvents()
        window._hide_toast()
        window.grab().save(str(report_file.parent / "selftest_library.png"))
        report["library"] = counts
        window._set_page("profiles")
        for _ in range(3):
            app.processEvents()
        before_backups = set(window.backup_dir.glob("*.bak")) if window.backup_dir.exists() else set()
        assert window.save_current(False)
        for _ in range(3):
            app.processEvents()
        after_backups = set(window.backup_dir.glob("*.bak")) if window.backup_dir.exists() else set()
        assert not doc.dirty
        assert after_backups - before_backups
        reloaded = SpdFile.from_file(doc.file.path)
        assert reloaded.base_crc_ok and reloaded.xmp_header_crc_ok and reloaded.expo_crc_ok
        assert reloaded.get_profile(page.selected_slot).cl_ticks == 32
        assert reloaded.serial_number == "0104EEF6" and reloaded.part_number == "DDR5 STUDIO SELFTEST"
        assert reloaded.base_timings()["tRFC1_slr"] == 410
        assert reloaded.get_profile(page.selected_slot).timings["tRFC2"] == 220
        report["save"] = {"backup": str(sorted(after_backups - before_backups)[-1]), "crc_valid": True}
        window.grab().save(str(report_file.parent / "selftest_profiles_saved.png"))
        report["passed"] = True
    except Exception:
        report["error"] = traceback.format_exc()
    finally:
        try:
            for d in window.docs:
                d.saved_snapshot = d.file.snapshot()
            window.close()
        except Exception:
            pass
        report_file.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if report.get("passed") else 1


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    app = create_application([sys.argv[0]])
    try:
        window = MainWindow(data_dir=args.data_dir, initial_files=args.files)
        window.show()
        if args.self_test:
            app.processEvents()
            return run_self_test(window, args.self_test)
        return app.exec()
    except Exception as exc:
        details = traceback.format_exc()
        try:
            box = QMessageBox()
            box.setIcon(QMessageBox.Icon.Critical)
            box.setWindowTitle(APP_NAME)
            box.setText("Не удалось запустить приложение.")
            box.setInformativeText(str(exc))
            box.setDetailedText(details)
            box.exec()
        except Exception:
            print(details, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
