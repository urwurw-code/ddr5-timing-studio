"""Главное окно DDR5 Timing Studio."""
from __future__ import annotations

import os
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QByteArray, QSettings, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import (
    QAction,
    QCloseEvent,
    QDesktopServices,
    QFont,
    QIcon,
    QKeySequence,
    QPixmap,
)
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .. import APP_NAME, __version__
from ..core.constants import SPD_SIZE, SlotId, XMP_HEADER_OFFSET
from ..core.library import LibraryEntry, ProfileLibrary, default_data_dir
from ..core.spd_library import SpdImageLibrary
from ..core.spd import SpdError, SpdFile, SpdFormatError, transfer_profile
from ..core.timing import (
    MODE_PRESERVE_CYCLES,
    MODE_PRESERVE_NS,
    make_template_profile,
)
from . import theme
from .dialogs import (
    BaseDialog,
    NewProfileDialog,
    TransferDialog,
    ask_confirm,
    ask_save_changes,
    show_error_dialog,
)
from .icons import icon
from .pages import JedecPage, LibraryPage, ProfilesPage, WelcomePage, clear_layout
from .hardware_page import HardwarePage
from .spd_library_page import SpdLibraryPage
from .theme_dialog import ThemeGalleryDialog
from .widgets import ToggleSwitch, apply_shadow, icon_label, label, make_button, repolish


@dataclass
class Document:
    file: SpdFile
    saved_snapshot: bytes
    undo_stack: list[tuple[bytes, str]] = field(default_factory=list)
    redo_stack: list[tuple[bytes, str]] = field(default_factory=list)
    spd_image_id: int | None = None

    @property
    def dirty(self) -> bool:
        return self.file.snapshot() != self.saved_snapshot

    @property
    def file_name(self) -> str:
        return self.file.file_name


class MainWindow(QMainWindow):
    def __init__(self, data_dir: str | Path | None = None, initial_files: list[str] | None = None) -> None:
        super().__init__()
        self.data_dir = Path(data_dir).expanduser() if data_dir else default_data_dir()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.backup_dir = self.data_dir / "backups"
        self.library = ProfileLibrary(self.data_dir / "library.db")
        self.spd_library = SpdImageLibrary(self.data_dir / "library.db")
        self.docs: list[Document] = []
        self.active_index = -1
        self.active_page = "welcome"
        self.settings_path = self.data_dir / "settings.ini"
        self._settings = QSettings(str(self.settings_path), QSettings.Format.IniFormat)
        self.theme_manager = theme.ThemeManager(self.data_dir)
        saved_theme = self.theme_manager.get(str(self._settings.value("theme", theme.DEFAULT_THEME_ID)))
        self.current_theme = saved_theme or self.theme_manager.default()
        theme.apply_theme(QApplication.instance(), self.current_theme)
        self.last_dir = str(self._settings.value("lastDir", str(Path.home())))
        recent = self._settings.value("recentFiles", [])
        if isinstance(recent, str):
            recent = [recent]
        self.recent: list[str] = [str(x) for x in (recent or []) if x]
        self._toast_timer = QTimer(self)
        self._toast_timer.setSingleShot(True)
        self._toast_timer.timeout.connect(self._hide_toast)

        self.setWindowTitle(APP_NAME)
        icon_path = theme.ASSETS_DIR / "logo.ico"
        if icon_path.exists():
            self.setWindowIcon(QIcon(str(icon_path)))
        self.resize(1540, 960)
        self.setMinimumSize(1240, 760)
        self._build_ui()
        self._build_shortcuts()
        geo = self._settings.value("geometry")
        if isinstance(geo, QByteArray) and not geo.isEmpty():
            self.restoreGeometry(geo)
        self._build_toast()
        self.library_changed()
        self.refresh_all()
        self._set_page("welcome")
        if initial_files:
            QTimer.singleShot(0, lambda: self.open_paths(list(initial_files or [])))

    # --------------------------------------------------------------- свойства
    @property
    def current_doc(self) -> Document | None:
        if 0 <= self.active_index < len(self.docs):
            return self.docs[self.active_index]
        return None

    @property
    def has_documents(self) -> bool:
        return bool(self.docs)

    # --------------------------------------------------------------- построение
    def _build_ui(self) -> None:
        central = QFrame()
        central.setObjectName("AppRoot")
        self.setCentralWidget(central)
        outer = QVBoxLayout(central)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self._build_header())
        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        outer.addLayout(body, 1)
        body.addWidget(self._build_sidebar())
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(0)
        body.addWidget(right, 1)
        self.docbar = self._build_docbar()
        self.docbar.setVisible(False)
        rl.addWidget(self.docbar)
        self.stack = QStackedWidget()
        self.welcome = WelcomePage()
        self.welcome.open_requested.connect(self.open_dialog)
        self.welcome.demo_requested.connect(self.open_demo)
        self.welcome.recent_requested.connect(lambda p: self.open_paths([p]))
        self.profiles_page = ProfilesPage(self)
        self.jedec_page = JedecPage(self)
        self.library_page = LibraryPage(self, self.library)
        self.hardware_page = HardwarePage(self)
        self.spd_library_page = SpdLibraryPage(self, self.spd_library)
        self._page_widgets: dict[str, QWidget] = {}
        self._page_widgets["welcome"] = self._wrap_page(self.welcome, (28, 8, 28, 20))
        self._page_widgets["profiles"] = self._wrap_page(self.profiles_page, (24, 16, 24, 12))
        self._page_widgets["jedec"] = self._wrap_page(self.jedec_page, (24, 16, 24, 12))
        self._page_widgets["library"] = self._wrap_page(self.library_page, (24, 16, 24, 12))
        self._page_widgets["hardware"] = self._wrap_page(self.hardware_page, (24, 16, 24, 12))
        self._page_widgets["spd_library"] = self._wrap_page(self.spd_library_page, (24, 16, 24, 12))
        for key in ("welcome", "profiles", "jedec", "hardware", "library", "spd_library"):
            self.stack.addWidget(self._page_widgets[key])
        rl.addWidget(self.stack, 1)
        outer.addWidget(self._build_statusbar())

    def _wrap_page(self, page: QWidget, margins: tuple[int, int, int, int]) -> QWidget:
        holder = QWidget()
        lay = QVBoxLayout(holder)
        lay.setContentsMargins(*margins)
        lay.setSpacing(0)
        lay.addWidget(page)
        return holder

    def _build_header(self) -> QFrame:
        header = QFrame()
        header.setObjectName("AppHeader")
        header.setFixedHeight(78)
        lay = QHBoxLayout(header)
        lay.setContentsMargins(24, 0, 24, 0)
        lay.setSpacing(12)
        logo = QLabel()
        logo_path = theme.ASSETS_DIR / "logo.png"
        if logo_path.exists():
            pix = QPixmap(str(logo_path)).scaled(
                46, 46, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
            )
            logo.setPixmap(pix)
        else:
            logo.setPixmap(icon("chip", theme.ACCENT, 40).pixmap(40, 40))
        logo.setFixedSize(48, 48)
        lay.addWidget(logo)
        titles = QVBoxLayout()
        titles.setSpacing(2)
        titles.addWidget(label(APP_NAME, "AppTitle"))
        sub = label("РЕДАКТОР DDR5 SPD  ·  XMP 3.0  ·  AMD EXPO", "AppSubtitle")
        titles.addWidget(sub)
        lay.addLayout(titles)
        lay.addStretch(1)
        self.theme_btn = make_button("Тема", "palette", "ghost", icon_size=16)
        self.theme_btn.setToolTip(f"Оформление · текущая тема: {self.current_theme.name}. Нажмите, чтобы выбрать другую или создать свою.")
        self.theme_btn.clicked.connect(self.open_theme_dialog)
        lay.addWidget(self.theme_btn)
        self.open_btn = make_button("Открыть SPD", "folder", "top_open", icon_size=17)
        self.open_btn.setToolTip("Открыть один или несколько дампов DDR5 SPD (Ctrl+O)")
        self.open_btn.clicked.connect(self.open_dialog)
        self.save_as_btn = make_button("Сохранить как", "copy", "secondary")
        self.save_as_btn.setToolTip("Сохранить образ под новым именем (Ctrl+Shift+S)")
        self.save_as_btn.clicked.connect(lambda: self.save_current(save_as=True))
        self.save_btn = make_button("Сохранить", "save", "top_save", icon_color=theme.ACCENT_INK, icon_size=17)
        self.save_btn.setToolTip("Записать изменения в SPD (Ctrl+S). Перед перезаписью создаётся резервная копия.")
        self.save_btn.clicked.connect(lambda: self.save_current(save_as=False))
        lay.addWidget(self.open_btn)
        lay.addSpacing(4)
        lay.addWidget(self.save_as_btn)
        lay.addWidget(self.save_btn)
        return header

    # --------------------------------------------------------------- оформление
    def open_theme_dialog(self) -> None:
        dlg = ThemeGalleryDialog(self, self.theme_manager, self.current_theme.id)
        if dlg.exec() == QDialog.DialogCode.Accepted and dlg.selected_theme is not None:
            self.set_theme(dlg.selected_theme.id)

    def set_theme(self, theme_id: str) -> bool:
        new_theme = self.theme_manager.get(theme_id)
        if new_theme is None:
            return False
        if new_theme.id == self.current_theme.id:
            return True
        selected_slot = self.profiles_page.selected_slot if hasattr(self, "profiles_page") else None
        active_page = self.active_page
        self.current_theme = new_theme
        self._settings.setValue("theme", new_theme.id)
        self._settings.sync()
        app = QApplication.instance()
        theme.apply_theme(app, new_theme)
        old_hw = getattr(self, "hardware_page", None)
        if old_hw is not None:
            try:
                old_hw.close_device()
            except Exception:
                pass
        # Пересобираем интерфейс, чтобы все inline-стили и иконки получили новые цвета.
        old = self.takeCentralWidget()
        if old is not None:
            old.hide()
            old.deleteLater()
        old_toast = getattr(self, "_toast_widget", None)
        if old_toast is not None:
            old_toast.hide()
            old_toast.deleteLater()
        self._build_ui()
        self._build_toast()
        self.library_changed()
        self.refresh_all(selected_slot)
        target_page = active_page if active_page in self._page_widgets else ("profiles" if self.current_doc else "welcome")
        if target_page in ("profiles", "jedec") and self.current_doc is None:
            target_page = "welcome"
        self._set_page(target_page)
        self._set_status(f"Тема оформления: {new_theme.name}", "success")
        self.toast(f"Тема применена: {new_theme.name}", "success", 2200)
        return True

    def _build_sidebar(self) -> QFrame:
        bar = QFrame()
        bar.setObjectName("Sidebar")
        bar.setFixedWidth(226)
        lay = QVBoxLayout(bar)
        lay.setContentsMargins(14, 16, 14, 14)
        lay.setSpacing(6)
        cap = label("РАБОЧЕЕ ПРОСТРАНСТВО", "MetricLabel")
        cap.setContentsMargins(7, 0, 0, 5)
        lay.addWidget(cap)
        self.nav_buttons: dict[str, QPushButton] = {}
        for key, text, ic in (
            ("profiles", "Профили разгона", "layers"),
            ("jedec", "JEDEC и SPD", "chip"),
            ("hardware", "Планка SPD (Arduino)", "zap"),
            ("library", "База профилей", "database"),
            ("spd_library", "База SPD", "file"),
        ):
            btn = QPushButton("  " + text)
            btn.setObjectName("NavBtn")
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setIcon(icon(ic, theme.MUTED, 18))
            btn.setIconSize(QSize(18, 18))
            btn.setMinimumHeight(44)
            btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            btn.clicked.connect(lambda checked=False, k=key: self._on_nav(k))
            self.nav_buttons[key] = btn
            lay.addWidget(btn)
        lay.addSpacing(8)
        line = QFrame()
        line.setObjectName("SectionLine")
        line.setFixedHeight(1)
        lay.addWidget(line)
        lay.addStretch(1)
        tip = QFrame()
        tip.setObjectName("SidebarTip")
        tl = QVBoxLayout(tip)
        tl.setContentsMargins(12, 11, 12, 11)
        tl.setSpacing(5)
        th = QHBoxLayout()
        th.setSpacing(6)
        th.addWidget(icon_label("shield", theme.ACCENT, 16))
        title = label("Сохранение без сюрпризов", "SectionTitle")
        title.setStyleSheet("font-size: 12px;")
        th.addWidget(title, 1)
        tl.addLayout(th)
        body = label(
            "Перед перезаписью файла создаётся резервная копия. CRC JEDEC, XMP и EXPO пересчитываются автоматически.",
            "Faint",
            wrap=True,
        )
        body.setStyleSheet(f"font-size: 11px; color: {theme.MUTED}; line-height: 1.35;")
        tl.addWidget(body)
        lay.addWidget(tip)
        tiny = label(f"v{__version__}  ·  локальный режим", "Faint")
        tiny.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(tiny)
        return bar

    def _build_docbar(self) -> QFrame:
        bar = QFrame()
        bar.setObjectName("DocBar")
        bar.setFixedHeight(52)
        self.docbar_layout = QHBoxLayout(bar)
        self.docbar_layout.setContentsMargins(20, 7, 20, 7)
        self.docbar_layout.setSpacing(6)
        return bar

    def _build_statusbar(self) -> QFrame:
        bar = QFrame()
        bar.setObjectName("StatusBar")
        bar.setFixedHeight(30)
        lay = QHBoxLayout(bar)
        lay.setContentsMargins(20, 0, 20, 0)
        lay.setSpacing(6)
        self.status_dot = QLabel("●")
        self.status_dot.setStyleSheet(f"color: {theme.SUCCESS}; font-size: 10px;")
        lay.addWidget(self.status_dot)
        self.status_label = label("Готово к работе", "Faint")
        self.status_label.setStyleSheet(f"font-size: 11px; color: {theme.MUTED};")
        lay.addWidget(self.status_label)
        lay.addStretch(1)
        self.status_meta = label("", "Faint")
        self.status_meta.setStyleSheet(f"font-size: 11px; color: {theme.FAINT};")
        lay.addWidget(self.status_meta)
        return bar

    def _build_toast(self) -> None:
        self._toast_widget = QFrame(self)
        self._toast_widget.setObjectName("Toast")
        apply_shadow(self._toast_widget, blur=30, y_offset=8, alpha=110)
        tl = QHBoxLayout(self._toast_widget)
        tl.setContentsMargins(14, 10, 16, 10)
        tl.setSpacing(9)
        self.toast_icon = QLabel()
        self.toast_icon.setFixedSize(20, 20)
        self.toast_text = QLabel("")
        self.toast_text.setWordWrap(True)
        self.toast_text.setStyleSheet(f"color: {theme.TOAST_TEXT}; font-size: 12.5px; font-weight: 550;")
        tl.addWidget(self.toast_icon, 0, Qt.AlignmentFlag.AlignTop)
        tl.addWidget(self.toast_text, 1)
        self._toast_widget.hide()

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._position_toast()

    def _position_toast(self) -> None:
        if not hasattr(self, "_toast_widget") or not self._toast_widget.isVisible():
            return
        self._toast_widget.adjustSize()
        x = max(12, (self.width() - self._toast_widget.width()) // 2)
        y = max(12, self.height() - self._toast_widget.height() - 54)
        self._toast_widget.move(x, y)

    def _build_shortcuts(self) -> None:
        def action(seq: str, callback: Callable) -> None:
            act = QAction(self)
            act.setShortcut(QKeySequence(seq))
            act.setShortcutContext(Qt.ShortcutContext.WindowShortcut)
            act.triggered.connect(callback)
            self.addAction(act)

        action("Ctrl+O", self.open_dialog)
        action("Ctrl+S", lambda: self.save_current(save_as=False))
        action("Ctrl+Shift+S", lambda: self.save_current(save_as=True))
        action("Ctrl+W", self.close_current_document)
        action("Ctrl+Z", self.undo_current)
        action("Ctrl+Y", self.redo_current)
        action("Ctrl+Shift+Z", self.redo_current)
        action("Ctrl+1", lambda: self._on_nav("profiles"))
        action("Ctrl+2", lambda: self._on_nav("jedec"))
        action("Ctrl+3", lambda: self._on_nav("library"))
        action("Ctrl+4", lambda: self._on_nav("hardware"))
        action("Ctrl+5", lambda: self._on_nav("spd_library"))

    # ------------------------------------------------------------------ уведомления
    def toast(self, message: str, level: str = "success", duration_ms: int = 3600) -> None:
        colors = {"success": theme.SUCCESS, "info": theme.INFO, "warning": theme.WARNING, "error": theme.ERROR}
        names = {"success": "check", "info": "info", "warning": "warning", "error": "warning"}
        color = colors.get(level, theme.ACCENT)
        self.toast_icon.setPixmap(icon(names.get(level, "info"), color, 18).pixmap(18, 18))
        self.toast_text.setText(message)
        self.toast_text.setMaximumWidth(620)
        self._toast_widget.setStyleSheet(
            f"QFrame#Toast {{ background: {theme.TOAST_BG}; border: 1px solid {color}; border-radius: 12px; }}"
        )
        self._toast_widget.show()
        self._toast_widget.raise_()
        self._position_toast()
        self._toast_timer.start(max(1200, int(duration_ms)))

    def _hide_toast(self) -> None:
        self._toast_widget.hide()

    def _set_status(self, text: str, level: str = "info") -> None:
        self.status_label.setText(text)
        color = {"success": theme.SUCCESS, "info": theme.MUTED, "warning": theme.WARNING, "error": theme.ERROR}.get(level, theme.MUTED)
        self.status_dot.setStyleSheet(f"color: {color}; font-size: 10px;")

    def show_error(self, title: str, message: str) -> None:
        show_error_dialog(self, title, message)

    # ------------------------------------------------------------------ навигация
    def _on_nav(self, key: str) -> None:
        if key in ("profiles", "jedec") and self.current_doc is None:
            self.toast("Сначала откройте SPD-файл: «Открыть SPD» вверху справа.", "info")
            self._set_page(self.active_page if self.active_page in ("library", "welcome") else "welcome")
            return
        self._set_page(key)

    def _set_page(self, key: str) -> None:
        if key in ("profiles", "jedec") and self.current_doc is None:
            key = "welcome"
        self.active_page = key
        for k, btn in self.nav_buttons.items():
            active = k == key
            btn.setChecked(active)
            ic = {"profiles": "layers", "jedec": "chip", "hardware": "zap", "library": "database", "spd_library": "file"}[k]
            btn.setIcon(icon(ic, theme.ACCENT if active else theme.MUTED, 18))
        self.stack.setCurrentWidget(self._page_widgets[key])
        if key == "library":
            self.library_page.refresh()
        elif key == "welcome":
            self.welcome.set_recent(self.recent)
        elif key == "profiles":
            self.profiles_page.refresh_from_document(
                self.current_doc.file if self.current_doc else None, self.profiles_page.selected_slot
            )
        elif key == "jedec":
            self.jedec_page.refresh_from_document(self.current_doc.file if self.current_doc else None)
        elif key == "hardware":
            self.hardware_page.refresh_from_document(self.current_doc.file if self.current_doc else None)
        elif key == "spd_library":
            self.spd_library_page.refresh()

    # ------------------------------------------------------------------ оболочка
    def refresh_all(self, selected_slot: SlotId | None = None) -> None:
        doc = self.current_doc
        pf = doc.file if doc else None
        self.profiles_page.refresh_from_document(pf, selected_slot)
        self.jedec_page.refresh_from_document(pf)
        self.library_page.refresh()
        self.hardware_page.refresh_from_document(pf)
        self.spd_library_page.refresh()
        self.refresh_shell()
        if doc is None:
            self._set_page("welcome")

    def refresh_shell(self) -> None:
        doc = self.current_doc
        self.save_as_btn.setEnabled(doc is not None)
        needs_save = False
        if doc is not None:
            f = doc.file
            needs_save = doc.dirty or (not f.base_crc_ok) or (f.xmp_header_present and not f.xmp_header_crc_ok) or (
                f.expo_present and not f.expo_crc_ok
            )
        self.save_btn.setEnabled(doc is not None and needs_save)
        title = APP_NAME
        if doc is not None:
            title = f"{doc.file_name}{'  ●' if doc.dirty else ''} — {APP_NAME}"
        self.setWindowTitle(title)
        self._refresh_docbar()
        counts = self.library.counts()
        lib_btn = self.nav_buttons.get("library")
        if lib_btn is not None:
            lib_btn.setText(f"  База профилей   {counts['total']}" if counts["total"] else "  База профилей")
        self.status_meta.setText(f"Локальная база: {counts['total']} проф.  ·  Резервные копии: {self.backup_dir}")
        self.docbar.setVisible(bool(self.docs))
        self.welcome.set_recent(self.recent)

    def _refresh_docbar(self) -> None:
        clear_layout(self.docbar_layout)
        for i, doc in enumerate(self.docs):
            active = i == self.active_index
            frame = QFrame()
            frame.setObjectName("DocChipActive" if active else "DocChip")
            fl = QHBoxLayout(frame)
            fl.setContentsMargins(7, 2, 3, 2)
            fl.setSpacing(1)
            name = doc.file_name
            if len(name) > 26:
                name = name[:23] + "…"
            tab = QPushButton(("●  " if doc.dirty else "") + name)
            tab.setObjectName("DocTab")
            tab.setProperty("active", active)
            tab.setCursor(Qt.CursorShape.PointingHandCursor)
            tab.setToolTip(str(doc.file.path) + ("\nЕсть несохранённые изменения" if doc.dirty else "\nИзменения сохранены"))
            tab.setStyleSheet(
                f"text-align: left; padding: 4px 5px; font-weight: {'700' if active else '500'};"
                f"color: {theme.TEXT if active else theme.MUTED}; background: transparent;"
            )
            tab.clicked.connect(lambda checked=False, idx=i: self.activate_doc(idx))
            fl.addWidget(tab)
            close = QPushButton()
            close.setObjectName("IconBtn")
            close.setIcon(icon("close", theme.MUTED if not active else theme.TEXT_SOFT, 13))
            close.setIconSize(QSize(13, 13))
            close.setFixedSize(24, 24)
            close.setCursor(Qt.CursorShape.PointingHandCursor)
            close.setToolTip("Закрыть файл (Ctrl+W)")
            close.clicked.connect(lambda checked=False, idx=i: self.close_document(idx))
            fl.addWidget(close)
            self.docbar_layout.addWidget(frame)
        plus = QPushButton()
        plus.setObjectName("IconBtn")
        plus.setIcon(icon("plus", theme.MUTED, 15))
        plus.setFixedSize(30, 30)
        plus.setCursor(Qt.CursorShape.PointingHandCursor)
        plus.setToolTip("Открыть ещё один SPD (Ctrl+O)")
        plus.clicked.connect(self.open_dialog)
        self.docbar_layout.addWidget(plus)
        self.docbar_layout.addStretch(1)
        doc = self.current_doc
        undo_btn = QPushButton()
        undo_btn.setObjectName("IconBtn")
        undo_btn.setIcon(icon("undo", theme.TEXT_SOFT if doc and doc.undo_stack else theme.DISABLED_TEXT, 16))
        undo_btn.setFixedSize(30, 30)
        undo_btn.setToolTip("Отменить последнее изменение (Ctrl+Z)")
        undo_btn.setEnabled(bool(doc and doc.undo_stack))
        undo_btn.clicked.connect(self.undo_current)
        redo_btn = QPushButton()
        redo_btn.setObjectName("IconBtn")
        redo_btn.setIcon(icon("redo", theme.TEXT_SOFT if doc and doc.redo_stack else theme.DISABLED_TEXT, 16))
        redo_btn.setFixedSize(30, 30)
        redo_btn.setToolTip("Повторить отменённое изменение (Ctrl+Y)")
        redo_btn.setEnabled(bool(doc and doc.redo_stack))
        redo_btn.clicked.connect(self.redo_current)
        self.docbar_layout.addWidget(undo_btn)
        self.docbar_layout.addWidget(redo_btn)

    # ---------------------------------------------------------------- документы
    def activate_doc(self, index: int) -> None:
        if 0 <= index < len(self.docs) and index != self.active_index:
            self.active_index = index
            self.refresh_all()
            if self.active_page not in ("profiles", "jedec", "library", "welcome"):
                self._set_page("profiles")
            elif self.active_page == "welcome":
                self._set_page("profiles")
            self._set_status(f"Активен файл: {self.current_doc.file_name}")

    def _remember_recent(self, path: str | Path) -> None:
        text = str(Path(path).resolve())
        self.recent = [text] + [r for r in self.recent if r != text]
        self.recent = self.recent[:10]
        self._settings.setValue("recentFiles", self.recent)
        self._settings.setValue("lastDir", text)
        self._settings.sync()
        self.welcome.set_recent(self.recent)

    def _forget_recent(self, path: str | Path) -> None:
        text = str(Path(path).resolve())
        self.recent = [r for r in self.recent if r != text]
        self._settings.setValue("recentFiles", self.recent)
        self._settings.sync()
        self.welcome.set_recent(self.recent)

    def open_dialog(self) -> None:
        start = self.last_dir or str(Path.home())
        current = self.current_doc
        if current is not None and current.file.path is not None:
            start = str(current.file.path.parent)
        paths, _ = QFileDialog.getOpenFileNames(
            self,
            "Открыть дамп DDR5 SPD",
            start,
            "DDR5 SPD (*.spd *.bin *.rom);;Все файлы (*)",
        )
        if paths:
            self.last_dir = str(Path(paths[0]).parent)
            self._settings.setValue("lastDir", self.last_dir)
            self._settings.sync()
            self.open_paths(paths)

    def open_paths(self, paths: list[str]) -> None:
        errors: list[str] = []
        new_doc: Document | None = None
        for path in paths:
            try:
                resolved = Path(path).expanduser().resolve()
            except Exception:
                errors.append(f"{path}: некорректный путь")
                continue
            existing_index = next(
                (i for i, d in enumerate(self.docs) if d.file.path is not None and d.file.path.resolve() == resolved),
                None,
            )
            if existing_index is not None:
                new_doc = self.docs[existing_index]
                continue
            try:
                spd = SpdFile.from_file(resolved)
            except Exception as exc:
                errors.append(f"{resolved.name}: {exc}")
                continue
            doc = Document(file=spd, saved_snapshot=spd.snapshot())
            self.docs.append(doc)
            new_doc = doc
            self._remember_recent(resolved)
        if new_doc is not None:
            self.active_index = self.docs.index(new_doc)
            self.refresh_all(selected_slot=None)
            self._set_page("profiles")
            self._set_status(f"Открыт SPD: {new_doc.file_name}", "success")
        if errors:
            self.show_error("Не удалось открыть часть файлов", "\n\n".join(errors))
        elif new_doc is None and not paths:
            return

    def open_demo(self) -> None:
        source = theme.ASSETS_DIR / "demo_ddr5_6800.spd"
        if not source.exists():
            self.show_error("Демо-файл не найден", f"Ожидался встроенный файл:\n{source}")
            return
        samples = self.data_dir / "samples"
        samples.mkdir(parents=True, exist_ok=True)
        target = samples / "demo_ddr5_6800.spd"
        if not target.exists():
            shutil.copyfile(source, target)
        self.open_paths([str(target)])

    def _save_document(self, doc: Document, save_as: bool = False, activate: bool = True) -> bool:
        if activate:
            try:
                self.active_index = self.docs.index(doc)
            except ValueError:
                pass
        target: Path | None = doc.file.path
        if save_as or target is None:
            if target is not None:
                suggested = str(target)
            else:
                suggested = str(Path(self.last_dir) / "ddr5_edited.spd")
            path, _ = QFileDialog.getSaveFileName(
                self, "Сохранить SPD как", suggested, "DDR5 SPD (*.spd);;Все файлы (*)"
            )
            if not path:
                return False
            target = Path(path)
            if target.suffix == "":
                target = target.with_suffix(".spd")
            self.last_dir = str(target.parent)
            self._settings.setValue("lastDir", self.last_dir)
            self._settings.sync()
        before = doc.file.snapshot()
        was_existing = target.exists()
        try:
            saved, backup = doc.file.save(target, backup_dir=self.backup_dir, make_backup=was_existing)
        except Exception as exc:
            doc.file.restore(before)
            self.show_error(
                "Не удалось сохранить SPD",
                f"Файл: {target}\n\n{exc}\n\nИзменения остались в программе — можно выбрать другое имя или повторить попытку.",
            )
            return False
        doc.saved_snapshot = doc.file.snapshot()
        self._remember_recent(saved)
        self.refresh_all(self.profiles_page.selected_slot)
        if self.active_page == "welcome":
            self._set_page("profiles")
        backup_note = " · резервная копия создана" if backup else ""
        self._set_status(f"Сохранено: {saved.name}{backup_note}", "success")
        self.toast(f"SPD сохранён: {saved.name}{backup_note}", "success")
        return True

    def save_current(self, save_as: bool = False) -> bool:
        doc = self.current_doc
        if doc is None:
            return False
        return self._save_document(doc, save_as=save_as)

    def close_current_document(self) -> None:
        if self.current_doc is not None:
            self.close_document(self.active_index)

    def close_document(self, index: int) -> None:
        if not 0 <= index < len(self.docs):
            return
        doc = self.docs[index]
        previous_active = self.current_doc
        was_active = index == self.active_index
        if was_active:
            self.active_index = index
        if doc.dirty:
            choice = ask_save_changes(self, doc.file_name)
            if choice == "cancel":
                return
            if choice == "save":
                if not self._save_document(doc, activate=was_active):
                    return
                if doc in self.docs:
                    index = self.docs.index(doc)
        removed = self.docs.pop(index)
        if not self.docs:
            self.active_index = -1
        elif was_active:
            self.active_index = min(index, len(self.docs) - 1)
        else:
            # Закрытие фонового файла не должно переключать текущий документ.
            self.active_index = (
                self.docs.index(previous_active)
                if previous_active in self.docs
                else max(0, min(index - 1, len(self.docs) - 1))
            )
        self.refresh_all()
        if self.docs:
            if self.active_page == "welcome":
                self._set_page("profiles")
        else:
            self._set_page("welcome")
        self._set_status(f"Закрыт файл: {removed.file_name}")

    # ------------------------------------------------------- мутации и история
    def note_mutation(self, doc: Document | SpdFile, before: bytes, description: str) -> None:
        wrapper: Document | None
        if isinstance(doc, Document):
            wrapper = doc
        else:
            wrapper = next((d for d in self.docs if d.file is doc), None)
            if wrapper is None:
                return
        doc = wrapper
        after = doc.file.snapshot()
        if before == after:
            return
        doc.undo_stack.append((before, description))
        doc.redo_stack.clear()
        self.refresh_shell()
        self._set_status(f"Изменено: {description}  ·  не забудьте сохранить", "warning")

    def _text_focus(self) -> QWidget | None:
        fw = QApplication.focusWidget()
        if isinstance(fw, (QLineEdit, QAbstractSpinBox, QComboBox)):
            return fw
        return None

    def undo_current(self) -> None:
        fw = self._text_focus()
        if fw is not None:
            if isinstance(fw, QLineEdit):
                fw.undo()
            elif hasattr(fw, "lineEdit") and callable(fw.lineEdit):
                le = fw.lineEdit()
                if le is not None:
                    le.undo()
            return
        doc = self.current_doc
        if doc is None or not doc.undo_stack:
            return
        current = doc.file.snapshot()
        snap, desc = doc.undo_stack.pop()
        doc.redo_stack.append((current, desc))
        doc.file.restore(snap)
        self.refresh_all(self.profiles_page.selected_slot)
        self._set_status(f"Отменено: {desc}", "info")
        self.toast(f"Отменено: {desc}", "info", 2200)

    def redo_current(self) -> None:
        fw = self._text_focus()
        if fw is not None:
            if isinstance(fw, QLineEdit):
                fw.redo()
            elif hasattr(fw, "lineEdit") and callable(fw.lineEdit):
                le = fw.lineEdit()
                if le is not None:
                    le.redo()
            return
        doc = self.current_doc
        if doc is None or not doc.redo_stack:
            return
        current = doc.file.snapshot()
        snap, desc = doc.redo_stack.pop()
        doc.undo_stack.append((current, desc))
        doc.file.restore(snap)
        self.refresh_all(self.profiles_page.selected_slot)
        self._set_status(f"Повторено: {desc}", "info")
        self.toast(f"Повторено: {desc}", "info", 2200)

    # ----------------------------------------------------- операции с профилями
    def open_transfer(self, source_doc: SpdFile | None, source_slot: SlotId, move: bool) -> None:
        if source_doc is None:
            return
        real_docs = [d.file for d in self.docs]
        if not real_docs:
            self.toast("Сначала откройте хотя бы один SPD.", "warning")
            return
        if source_doc.get_profile(source_slot) is None:
            self.toast(f"Профиль {source_slot.label} отсутствует.", "warning")
            return
        dlg = TransferDialog(self, real_docs, source_doc, source_slot, move=move)
        if dlg.exec() != dlg.DialogCode.Accepted:
            return
        option = dlg.result_option
        if option is None:
            return
        self._execute_transfer(source_doc, source_slot, option.doc, option.slot, move)

    def _execute_transfer(
        self,
        source_doc: SpdFile,
        source_slot: SlotId,
        dest_doc: SpdFile,
        dest_slot: SlotId,
        move: bool,
    ) -> bool:
        touched_docs: list[Document] = []
        for d in self.docs:
            if d.file is dest_doc or d.file is source_doc:
                touched_docs.append(d)
        before = {id(d): d.file.snapshot() for d in touched_docs}
        try:
            result = transfer_profile(source_doc, source_slot, dest_doc, dest_slot, move=move)
        except Exception as exc:
            for d in touched_docs:
                d.file.restore(before[id(d)])
            self.refresh_all()
            self.show_error("Не удалось выполнить операцию", str(exc))
            return False
        desc = result.message
        dest_wrapper = next((d for d in self.docs if d.file is dest_doc), None)
        for d in touched_docs:
            if before[id(d)] != d.file.snapshot():
                d.undo_stack.append((before[id(d)], desc))
                d.redo_stack.clear()
        if dest_wrapper is not None:
            self.active_index = self.docs.index(dest_wrapper)
        self.refresh_all(dest_slot)
        self._set_page("profiles")
        if self.active_page == "welcome":
            self._set_page("profiles")
        self._set_status(desc + ("  ·  не забудьте сохранить" if touched_docs else ""), "success")
        extras = []
        if result.converted:
            extras.append("конвертация формата")
        if result.removed:
            extras.append("удалены пересекающиеся: " + ", ".join(result.removed))
        self.toast(desc + ("  ·  " + "  ·  ".join(extras) if extras else ""), "success", 4800)
        return True

    def delete_profile(self, doc: SpdFile | None, slot: SlotId) -> None:
        if doc is None:
            return
        prof = doc.get_profile(slot)
        if prof is None:
            return
        detail = "Операцию можно отменить кнопкой «Отменить» до сохранения файла. Слот станет свободным."
        if slot.fmt == "expo":
            remaining = sum(1 for s in (SlotId("expo", 1), SlotId("expo", 2)) if s != slot and doc.get_profile(s) is not None)
            if not remaining:
                detail += " Это последний EXPO-профиль: блок EXPO будет удалён, а слоты XMP 3/4 освободятся."
        if not ask_confirm(
            self,
            f"Удалить {slot.label}?",
            f"Профиль «{prof.display_name}» будет удалён из SPD-образа.",
            detail=detail,
            confirm_text="Удалить профиль",
            danger=True,
            icon_name="trash",
        ):
            return
        wrapper = next((d for d in self.docs if d.file is doc), None)
        if wrapper is None:
            return
        before = doc.snapshot()
        try:
            doc.delete_profile(slot)
        except Exception as exc:
            self.show_error("Не удалось удалить профиль", str(exc))
            self.refresh_all()
            return
        self.note_mutation(wrapper, before, f"Удалён {slot.label}")
        self.refresh_all(None)
        self._set_status(f"Профиль {slot.label} удалён  ·  не забудьте сохранить", "warning")
        self.toast(f"{slot.label} удалён из SPD. Файл ещё не перезаписан.", "info")

    def open_new_profile(self, doc: SpdFile | None, preferred_slot: SlotId | None = None) -> None:
        if doc is None:
            return
        dlg = NewProfileDialog(self, doc, preferred_slot)
        if dlg.exec() != dlg.DialogCode.Accepted:
            return
        slot = dlg.selected_slot
        rate = dlg.rate_mt
        if slot is None or rate is None:
            return
        conflicts = []
        if slot.fmt == "expo" and not doc.expo_present:
            conflicts = [s.label for s in (SlotId("xmp", 3), SlotId("xmp", 4)) if doc.get_profile(s) is not None]
        if conflicts:
            if not ask_confirm(
                self,
                "Создать блок EXPO?",
                "Область EXPO пересекается со слотами XMP 3 и 4. Чтобы создать EXPO, эти профили будут удалены.",
                detail="Будут удалены: " + ", ".join(conflicts) + ". Операцию можно отменить кнопкой «Отменить» до сохранения файла.",
                confirm_text="Создать EXPO и заменить",
                danger=True,
                icon_name="warning",
            ):
                return
        wrapper = next((d for d in self.docs if d.file is doc), None)
        if wrapper is None:
            return
        before = doc.snapshot()
        try:
            prof = make_template_profile(slot.fmt, rate, slot)
            removed = doc.write_profile(slot, prof, allow_remove_conflicts=True)
        except Exception as exc:
            doc.restore(before)
            self.show_error("Не удалось создать профиль", str(exc))
            return
        desc = f"Создан {slot.label} · {rate} MT/s" + (" · заменены " + ", ".join(s.label for s in removed) if removed else "")
        self.note_mutation(wrapper, before, desc)
        self.refresh_all(slot)
        self._set_page("profiles")
        self.profiles_page.editor_scroll.verticalScrollBar().setValue(0)
        self._set_status(desc + "  ·  не забудьте сохранить", "success")
        self.toast(f"Создан {slot.label}: {rate} MT/s · CL {prof.cl_ticks}. Проверьте тайминги и сохраните SPD.", "success", 4400)

    # ------------------------------------------------------------ работа с базой
    def library_changed(self, select_id: int | None = None) -> None:
        self.library_page.refresh(select_id)
        self.refresh_shell()

    def export_profile_to_db(self, doc: SpdFile | None, slot: SlotId) -> None:
        if doc is None:
            return
        prof = doc.get_profile(slot)
        if prof is None:
            self.toast(f"Профиль {slot.label} отсутствует.", "warning")
            return
        try:
            entry, created = self.library.add(
                prof,
                source_file=doc.file_name,
                source_slot=slot.label,
                part_number=doc.part_number,
                vendor=doc.dram_manufacturer_id,
            )
        except Exception as exc:
            self.show_error("Не удалось сохранить профиль в базу", str(exc))
            return
        self.library_changed(entry.id)
        if created:
            self.toast(f"Профиль сохранён в базу: «{entry.name}» (#{entry.id}).", "success")
            self._set_status(f"В базу добавлен профиль {slot.label} · {prof.data_rate} MT/s · CL {prof.cl_ticks}", "success")
        else:
            self.toast(f"Такой профиль уже есть в базе: «{entry.name}» (#{entry.id}).", "info")

    def export_all_profiles_to_db(self, doc: SpdFile | None) -> None:
        if doc is None:
            return
        profiles = doc.profiles
        if not profiles:
            self.toast("В этом SPD нет профилей для сохранения в базу.", "info")
            return
        created = existing = 0
        last_id: int | None = None
        try:
            for prof in profiles:
                entry, was_created = self.library.add(
                    prof,
                    source_file=doc.file_name,
                    source_slot=prof.slot.label,
                    part_number=doc.part_number,
                    vendor=doc.dram_manufacturer_id,
                )
                last_id = entry.id
                if was_created:
                    created += 1
                else:
                    existing += 1
        except Exception as exc:
            self.show_error("Не удалось сохранить профили в базу", str(exc))
            return
        self.library_changed(last_id)
        if created:
            msg = f"В базу добавлено профилей: {created}." + (f" Уже были в базе: {existing}." if existing else "")
            self.toast(msg, "success", 4200)
            self._set_status(msg, "success")
        else:
            self.toast(f"Все эти профили уже есть в базе ({existing}).", "info")

    def add_library_entry_to_spd(self, entry: LibraryEntry) -> None:
        if not self.docs:
            self.toast("Сначала откройте SPD-файл, затем добавьте в него профиль из базы.", "warning")
            return
        try:
            profile = entry.profile
        except Exception as exc:
            self.show_error("Не удалось прочитать профиль из базы", str(exc))
            return
        # Временный носитель профиля: источник для универсального мастера TransferDialog.
        raw = bytearray(SPD_SIZE)
        raw[0] = 0x30
        raw[1] = 0x10
        raw[2] = 0x12
        raw[3] = 0x02
        fake = SpdFile(bytes(raw), Path("База профилей"))
        try:
            src_slot = profile.slot
            fake.write_profile(src_slot, profile)
        except Exception as exc:
            # На случай нестандартного слота в старой записи.
            fallback = SlotId(profile.fmt, 1)
            try:
                fake = SpdFile(bytes(raw), Path("База профилей"))
                p = profile.clone()
                p.slot = fallback
                p.raw_block = b""
                fake.write_profile(fallback, p)
                src_slot = fallback
            except Exception as exc2:
                self.show_error("Не удалось подготовить профиль из базы", str(exc2))
                return
        if fake.get_profile(src_slot) is None:
            self.show_error("Не удалось подготовить профиль из базы", "Профиль пуст или повреждён.")
            return
        self.open_transfer(fake, src_slot, False)

    # ------------------------------------------------------------- завершение
    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        try:
            if hasattr(self, "hardware_page"):
                self.hardware_page.close_device()
        except Exception:
            pass
        for doc in list(self.docs):
            if not doc.dirty:
                continue
            # Диалог должен быть поверх, даже если документ не активен.
            try:
                self.active_index = self.docs.index(doc)
            except ValueError:
                pass
            choice = ask_save_changes(self, doc.file_name)
            if choice == "cancel":
                event.ignore()
                return
            if choice == "save":
                if not self._save_document(doc, activate=True):
                    event.ignore()
                    return
        try:
            self._settings.setValue("geometry", self.saveGeometry())
            self._settings.setValue("recentFiles", self.recent)
            self._settings.setValue("lastDir", self.last_dir)
            self._settings.sync()
        except Exception:
            pass
        event.accept()
