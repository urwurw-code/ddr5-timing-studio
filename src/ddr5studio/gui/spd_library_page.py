"""Страница «База SPD» — единая библиотека полных образов SPD (1024 байта)."""
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..core.spd_library import SpdImage, SpdImageLibrary, SpdLibraryError, SpdImageRevision
from . import theme
from .dialogs import ask_confirm
from .icons import icon
from .pages import clear_layout
from .widgets import Card, MetricCard, divider, icon_label, label, make_button

if TYPE_CHECKING:
    from .main_window import MainWindow


SORT_ITEMS = (
    ("Сначала новые", "updated_desc"),
    ("Сначала старые", "updated_asc"),
    ("По имени А → Я", "name"),
    ("По имени Я → А", "name_desc"),
    ("По частоте ↑", "rate_asc"),
    ("По частоте ↓", "rate_desc"),
    ("По числу ревизий", "revision_desc"),
)


class SpdLibraryPage(QWidget):
    def __init__(self, host: "MainWindow", library: SpdImageLibrary) -> None:
        super().__init__(host)
        self.host = host
        self.library = library
        self.entries: list[SpdImage] = []
        self.selected_id: int | None = None
        self._row_ids: list[int] = []
        self._history: list[SpdImageRevision] = []
        self._detail_meta: dict[str, QWidget] = {}
        self._build_static()
        self.refresh()

    # ------------------------------------------------------------------ UI
    def _build_static(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)

        head = QHBoxLayout()
        head.setSpacing(8)
        titles = QVBoxLayout()
        titles.setSpacing(2)
        titles.addWidget(label("База содержимого SPD", "PageTitle"))
        titles.addWidget(label(
            "Единая база полных 1024-байтных образов SPD в library.db: ревизии, метаданные, теги, заметки, поиск и экспорт.",
            "PageSubtitle", wrap=True,
        ))
        head.addLayout(titles, 1)
        self.add_from_doc_btn = make_button("Из открытого SPD", "plus", "primary", icon_size=16)
        self.add_from_doc_btn.setToolTip("Сохранить текущий документ редактора как новую запись базы SPD")
        self.add_from_doc_btn.clicked.connect(self._add_from_document)
        head.addWidget(self.add_from_doc_btn)
        self.import_files_btn = make_button("Импорт SPD…", "download", "secondary")
        self.import_files_btn.setToolTip("Импортировать один или несколько SPD-файлов в единую базу")
        self.import_files_btn.clicked.connect(self._import_files)
        head.addWidget(self.import_files_btn)
        self.import_folder_btn = make_button("Папку…", "folder", "ghost")
        self.import_folder_btn.setToolTip("Импортировать все .spd/.bin/.rom из выбранной папки (включая подпапки)")
        self.import_folder_btn.clicked.connect(self._import_folder)
        head.addWidget(self.import_folder_btn)
        self.export_json_btn = make_button("Экспорт JSON", "export", "secondary")
        self.export_json_btn.setToolTip("Выгрузить всю базу SPD (включая ревизии) в JSON")
        self.export_json_btn.clicked.connect(self._export_json)
        head.addWidget(self.export_json_btn)
        self.import_json_btn = make_button("Импорт JSON", "download", "ghost")
        self.import_json_btn.clicked.connect(self._import_json)
        head.addWidget(self.import_json_btn)
        root.addLayout(head)

        stats = QHBoxLayout()
        stats.setSpacing(10)
        self.stat_total = MetricCard("ВСЕГО ОБРАЗОВ", "0", "полных SPD в локальной базе", theme.ACCENT)
        self.stat_fav = MetricCard("В ИЗБРАННОМ", "0", "быстрый доступ к нужным SPD", None)
        self.stat_profiles = MetricCard("С ПРОФИЛЯМИ", "0", "образов с XMP/EXPO", theme.XMP)
        self.stat_revisions = MetricCard("РЕВИЗИЙ", "0", "история изменений образов", None)
        for m in (self.stat_total, self.stat_fav, self.stat_profiles, self.stat_revisions):
            stats.addWidget(m, 1)
        root.addLayout(stats)

        filters = QHBoxLayout()
        filters.setSpacing(6)
        self.search_edit = QLineEdit()
        self.search_edit.setObjectName("SearchEdit")
        self.search_edit.setPlaceholderText("Поиск: имя, теги, Part Number, серийник, заметки, SHA…")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setMinimumWidth(260)
        self.search_edit.setMinimumHeight(36)
        self.search_edit.addAction(icon("search", theme.MUTED, 16), QLineEdit.ActionPosition.LeadingPosition)
        self.search_edit.textChanged.connect(self._on_filter_changed)
        filters.addWidget(self.search_edit, 1)
        self.fav_combo = QComboBox()
        self.fav_combo.addItem("Все записи", None)
        self.fav_combo.addItem("★ Избранные", True)
        self.fav_combo.addItem("☆ Обычные", False)
        self.fav_combo.setToolTip("Фильтр по избранному")
        self.fav_combo.currentIndexChanged.connect(self._on_filter_changed)
        filters.addWidget(self.fav_combo)
        self.format_combo = QComboBox()
        self.format_combo.addItem("Любые профили", None)
        self.format_combo.addItem("С XMP", "xmp")
        self.format_combo.addItem("С EXPO", "expo")
        self.format_combo.addItem("Без XMP/EXPO", "none")
        self.format_combo.setToolTip("Фильтр по наличию XMP/EXPO")
        self.format_combo.currentIndexChanged.connect(self._on_filter_changed)
        filters.addWidget(self.format_combo)
        self.category_combo = QComboBox()
        self.category_combo.setToolTip("Фильтр по категории")
        self.category_combo.setMinimumWidth(110)
        self.category_combo.currentIndexChanged.connect(self._on_filter_changed)
        filters.addWidget(self.category_combo)
        self.tag_combo = QComboBox()
        self.tag_combo.setToolTip("Фильтр по тегу")
        self.tag_combo.setMinimumWidth(100)
        self.tag_combo.currentIndexChanged.connect(self._on_filter_changed)
        filters.addWidget(self.tag_combo)
        self.sort_combo = QComboBox()
        for text, key in SORT_ITEMS:
            self.sort_combo.addItem(text, key)
        self.sort_combo.currentIndexChanged.connect(self._on_filter_changed)
        filters.addWidget(self.sort_combo)
        self.refresh_btn = make_button("Обновить", "refresh", "ghost", icon_size=14)
        self.refresh_btn.clicked.connect(lambda: self.refresh(self.selected_id))
        filters.addWidget(self.refresh_btn)
        root.addLayout(filters)
        self.count_label = label("", "Faint")
        root.addWidget(self.count_label)

        body = QHBoxLayout()
        body.setSpacing(12)
        root.addLayout(body, 1)

        table_card = Card()
        tl = QVBoxLayout(table_card)
        tl.setContentsMargins(5, 5, 5, 5)
        tl.setSpacing(0)
        self.table_stack = QStackedWidget()
        self.table = QTableWidget(0, 7)
        self.table.setObjectName("LibraryTable")
        self.table.setHorizontalHeaderLabels(["★", "НАЗВАНИЕ", "МОДУЛЬ", "ЧАСТОТА", "ПРОФИЛИ", "ТЕГИ", "РЕВ."])
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(48)
        self.table.horizontalHeader().setFixedHeight(36)
        self.table.setShowGrid(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.table.setMouseTracking(True)
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        hh.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        hh.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        hh.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        hh.setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
        hh.setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        hh.setSectionResizeMode(6, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(0, 38)
        self.table.setColumnWidth(3, 92)
        self.table.setColumnWidth(4, 92)
        self.table.setColumnWidth(6, 48)
        self.table.itemSelectionChanged.connect(self._on_selection_changed)
        self.table.itemDoubleClicked.connect(lambda _it: self._open_entry())
        self.table_stack.addWidget(self.table)
        self.empty_host = QWidget()
        el = QVBoxLayout(self.empty_host)
        el.setAlignment(Qt.AlignmentFlag.AlignCenter)
        el.setSpacing(8)
        ic = QLabel()
        ic.setPixmap(icon("database", theme.FAINT, 54).pixmap(54, 54))
        ic.setAlignment(Qt.AlignmentFlag.AlignCenter)
        el.addWidget(ic, 0, Qt.AlignmentFlag.AlignHCenter)
        self.empty_title = label("База SPD пока пуста", "EmptyTitle")
        self.empty_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_title.setStyleSheet("font-size: 21px;")
        el.addWidget(self.empty_title)
        self.empty_sub = label(
            "Импортируйте SPD-файлы кнопкой «Импорт SPD…» или сохраните открытый документ кнопкой «Из открытого SPD».\n"
            "Каждый образ хранится целиком в единой SQLite-базе вместе с историей ревизий.",
            "EmptySubtitle", wrap=True,
        )
        self.empty_sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        el.addWidget(self.empty_sub)
        self.table_stack.addWidget(self.empty_host)
        tl.addWidget(self.table_stack)
        body.addWidget(table_card, 1)

        self.detail_panel = QFrame()
        self.detail_panel.setObjectName("DetailPanel")
        self.detail_panel.setFixedWidth(420)
        panel_l = QVBoxLayout(self.detail_panel)
        panel_l.setContentsMargins(2, 2, 2, 2)
        self.detail_scroll = QScrollArea()
        self.detail_scroll.setWidgetResizable(True)
        self.detail_scroll.setFrameShape(QFrame.Shape.NoFrame)
        # Горизонтальная прокрутка — только аварийный fallback; обычные поля и
        # кнопки должны укладываться в ширину панели без обрезания.
        self.detail_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.detail_host = QWidget()
        self.detail_host.setMinimumWidth(0)
        self.detail_layout = QVBoxLayout(self.detail_host)
        self.detail_layout.setContentsMargins(14, 13, 14, 13)
        self.detail_layout.setSpacing(7)
        self.detail_scroll.setWidget(self.detail_host)
        panel_l.addWidget(self.detail_scroll)
        body.addWidget(self.detail_panel)

    # ------------------------------------------------------------------ filters/refresh
    def _on_filter_changed(self, *_args) -> None:
        if not hasattr(self, "table"):
            return
        self.refresh(self.selected_id)

    def _filters(self) -> dict:
        fav = self.fav_combo.currentData()
        fmt = self.format_combo.currentData()
        kwargs: dict = {
            "search": self.search_edit.text(),
            "favorite": fav,
            "category": self.category_combo.currentData() or None,
            "tag": self.tag_combo.currentData() or None,
            "sort": str(self.sort_combo.currentData() or "updated_desc"),
        }
        if fmt == "xmp":
            kwargs["has_xmp"] = True
        elif fmt == "expo":
            kwargs["has_expo"] = True
        elif fmt == "none":
            kwargs["has_xmp"] = False
            kwargs["has_expo"] = False
        return kwargs

    def _reload_filter_choices(self) -> None:
        cats = self.library.categories()
        cur_cat = self.category_combo.currentData()
        self.category_combo.blockSignals(True)
        self.category_combo.clear()
        self.category_combo.addItem("Все категории", "")
        for c in cats:
            self.category_combo.addItem(c, c)
        idx = self.category_combo.findData(cur_cat or "")
        self.category_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.category_combo.blockSignals(False)
        tags = self.library.all_tags()
        cur_tag = self.tag_combo.currentData()
        self.tag_combo.blockSignals(True)
        self.tag_combo.clear()
        self.tag_combo.addItem("Все теги", "")
        for t in tags:
            self.tag_combo.addItem(t, t)
        idx = self.tag_combo.findData(cur_tag or "")
        self.tag_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.tag_combo.blockSignals(False)

    def refresh(self, select_id: int | None = None) -> None:
        if select_id is not None:
            self.selected_id = select_id
        self._reload_filter_choices()
        counts = self.library.counts()
        self.stat_total.set(str(counts["total"]), "полных SPD в локальной базе")
        self.stat_fav.set(str(counts["favorites"]), "отмечено звёздочкой")
        self.stat_profiles.set(str(int(counts["xmp"]) + int(counts["expo"])), f"XMP: {counts['xmp']} · EXPO: {counts['expo']}")
        self.stat_revisions.set(str(counts["revisions"]), f"история · {counts['total_size'] / 1024:.1f} КБ образов")
        self.entries = self.library.list_images(**self._filters())
        if self.selected_id is None or all(x.id != self.selected_id for x in self.entries):
            self.selected_id = self.entries[0].id if self.entries else None
        self.count_label.setText(f"Показано {len(self.entries)} из {counts['total']}")
        self._fill_table()
        entry = next((x for x in self.entries if x.id == self.selected_id), None)
        self._fill_detail(entry)
        self.export_json_btn.setEnabled(counts["total"] > 0)
        self.add_from_doc_btn.setEnabled(self.host.current_doc is not None)
        self._update_empty_state(counts["total"])

    def refresh_document_state(self) -> None:
        self.add_from_doc_btn.setEnabled(self.host.current_doc is not None)
        if self.selected_id is not None:
            image = self.library.get(self.selected_id)
            if image is not None:
                btn = self._detail_meta.get("update_from_doc_btn")
                if isinstance(btn, QPushButton):
                    btn.setEnabled(self.host.current_doc is not None)

    def _update_empty_state(self, total: int) -> None:
        if self.entries:
            self.table_stack.setCurrentWidget(self.table)
            return
        self.table_stack.setCurrentWidget(self.empty_host)
        if total == 0:
            self.empty_title.setText("База SPD пока пуста")
            self.empty_sub.setText(
                "Импортируйте SPD-файлы кнопкой «Импорт SPD…» или сохраните открытый документ кнопкой «Из открытого SPD».\n"
                "Каждый образ хранится целиком в единой SQLite-базе вместе с историей ревизий."
            )
        else:
            self.empty_title.setText("Ничего не найдено")
            self.empty_sub.setText("Измените поисковый запрос, избранное, категорию, тег или формат профилей.")

    def _fill_table(self) -> None:
        self.table.blockSignals(True)
        self.table.clearContents()
        self._row_ids = []
        self.table.setRowCount(len(self.entries))
        selected_row = -1
        for row, entry in enumerate(self.entries):
            self._row_ids.append(entry.id)
            star = QTableWidgetItem("★" if entry.favorite else "☆")
            star.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            star.setForeground(QColor(theme.WARNING if entry.favorite else theme.FAINT))
            star.setToolTip("В избранном — нажмите «В избранное / убрать» в карточке справа")
            name_item = QTableWidgetItem(entry.name)
            name_item.setData(Qt.ItemDataRole.UserRole, entry.id)
            name_item.setToolTip(f"{entry.name}\n{entry.subtitle}\nТеги: {entry.tags_text or '—'}\nИзменён: {entry.updated_at}")
            font = QFont("Segoe UI", 10)
            font.setWeight(QFont.Weight.DemiBold)
            name_item.setFont(font)
            module_item = QTableWidgetItem(entry.part_number or "—")
            module_item.setToolTip(f"Part Number: {entry.part_number or '—'}\nDRAM: {entry.dram_vendor or '—'} · SPD: {entry.spd_vendor or '—'}\nСерийник: {entry.serial_number or '—'}")
            rate_item = QTableWidgetItem(f"{entry.base_rate} MT/s")
            rate_item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            prof_bits = []
            if entry.xmp_count:
                prof_bits.append(f"XMP {entry.xmp_count}")
            if entry.expo_count:
                prof_bits.append(f"EXPO {entry.expo_count}")
            prof_item = QTableWidgetItem(" · ".join(prof_bits) if prof_bits else "—")
            prof_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            prof_item.setToolTip(entry.crc_summary)
            tags_item = QTableWidgetItem(entry.tags_text or "—")
            tags_item.setToolTip(f"Категория: {entry.category or '—'}\nОписание: {entry.description or '—'}\nЗаметки: {entry.notes or '—'}")
            rev_item = QTableWidgetItem(f"r{entry.revision}")
            rev_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            rev_item.setToolTip(f"Текущая ревизия {entry.revision}; создан {entry.created_date}; изменён {entry.updated_date}")
            for col, item in enumerate((star, name_item, module_item, rate_item, prof_item, tags_item, rev_item)):
                self.table.setItem(row, col, item)
            if entry.id == self.selected_id:
                selected_row = row
        self.table.blockSignals(False)
        if selected_row >= 0:
            self.table.selectRow(selected_row)
            self.table.scrollToItem(self.table.item(selected_row, 0))
        else:
            self.table.clearSelection()

    def _selected_ids(self) -> list[int]:
        rows = sorted({idx.row() for idx in self.table.selectionModel().selectedRows()}) if self.table.selectionModel() else []
        return [self._row_ids[r] for r in rows if 0 <= r < len(self._row_ids)]

    def _on_selection_changed(self) -> None:
        ids = self._selected_ids()
        self.selected_id = ids[0] if ids else None
        entry = self.library.get(self.selected_id) if self.selected_id is not None else None
        self._fill_detail(entry)

    # ------------------------------------------------------------------ detail panel
    def _fill_detail(self, image: SpdImage | None) -> None:
        clear_layout(self.detail_layout)
        self._detail_meta = {}
        self._history = []
        self.name_edit = self.description_edit = self.category_edit = self.tags_edit = None
        self.notes_edit = None
        self.history_combo = None
        if image is None:
            self.detail_layout.addStretch(1)
            ic = QLabel()
            ic.setPixmap(icon("database", theme.FAINT, 54).pixmap(54, 54))
            ic.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.detail_layout.addWidget(ic, 0, Qt.AlignmentFlag.AlignHCenter)
            title = label("Выберите образ SPD", "DetailTitle")
            title.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.detail_layout.addWidget(title)
            hint = label("Слева — все образы базы. Двойной клик открывает запись в редакторе.", "Muted", wrap=True)
            hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.detail_layout.addWidget(hint)
            self.detail_layout.addStretch(2)
            return
        full = self.library.get(image.id, with_data=True) or image
        top = QHBoxLayout()
        top.addWidget(icon_label("file", theme.ACCENT, 17))
        top.addWidget(label(f"ЗАПИСЬ #{image.id} · R{image.revision}", "CardTitle"), 1)
        fav_btn = make_button("★ В избранном" if image.favorite else "☆ В избранное", "star", "ghost", icon_size=14)
        fav_btn.setToolTip("Убрать/добавить в избранное")
        fav_btn.clicked.connect(self._toggle_favorite)
        top.addWidget(fav_btn)
        self._detail_meta["fav_btn"] = fav_btn
        self.detail_layout.addLayout(top)

        self.name_edit = QLineEdit(image.name)
        self.name_edit.setObjectName("NameEdit")
        self.name_edit.setMinimumWidth(0)
        self.name_edit.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.name_edit.setToolTip("Название записи в базе. Не пустое; имена записей уникальны.")
        self.detail_layout.addWidget(self.name_edit)
        self.detail_layout.addWidget(label("ОПИСАНИЕ", "FieldCaption"))
        self.description_edit = QLineEdit(image.description)
        self.description_edit.setMinimumWidth(0)
        self.description_edit.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.description_edit.setPlaceholderText("Краткое описание набора таймингов/модуля…")
        self.detail_layout.addWidget(self.description_edit)
        # Поля идут вертикально: в узкой правой панели два столбца обрезались.
        self.detail_layout.addWidget(label("КАТЕГОРИЯ", "FieldCaption"))
        self.category_edit = QLineEdit(image.category)
        self.category_edit.setMinimumWidth(0)
        self.category_edit.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.category_edit.setPlaceholderText("например, Kingbank 24Gb / OEM")
        self.detail_layout.addWidget(self.category_edit)
        self.detail_layout.addWidget(label("ТЕГИ (через запятую)", "FieldCaption"))
        self.tags_edit = QLineEdit(image.tags_text)
        self.tags_edit.setMinimumWidth(0)
        self.tags_edit.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.tags_edit.setPlaceholderText("6400, стабильно, 24Gb…")
        self.detail_layout.addWidget(self.tags_edit)
        self.detail_layout.addWidget(label("ЗАМЕТКИ", "FieldCaption"))
        self.notes_edit = QPlainTextEdit(image.notes)
        self.notes_edit.setMinimumWidth(0)
        self.notes_edit.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.notes_edit.setObjectName("HardwareLog")
        self.notes_edit.setFixedHeight(68)
        self.notes_edit.setPlaceholderText("Условия стабильности, напряжения, результаты тестов…")
        self.detail_layout.addWidget(self.notes_edit)
        apply_btn = make_button("Сохранить метаданные", "save", "primary", icon_size=14)
        apply_btn.setToolTip("Сохранить название, описание, категорию, теги, заметки и избранное")
        apply_btn.clicked.connect(self._apply_metadata)
        self.detail_layout.addWidget(apply_btn)
        self._detail_meta["apply_btn"] = apply_btn
        self.detail_layout.addWidget(divider())

        src_name = image.source_file or "—"
        src_dir = str(Path(image.source_path).parent) if image.source_path else ""
        meta_lines = [
            f"Part Number: {image.part_number or '—'}",
            f"DRAM vendor: {image.dram_vendor or '—'}",
            f"SPD vendor: {image.spd_vendor or '—'}",
            f"Серийный номер: {image.serial_number or '—'}",
            f"Плотность: {image.dram_density_gb} Гбит/чип",
            f"JEDEC: {image.base_rate} MT/s · XMP: {image.xmp_count} · EXPO: {image.expo_count}",
            f"CRC: {image.crc_summary}",
            f"SHA-256: {image.sha256[:16]}…{image.sha256[-8:]}",
            f"Создан: {image.created_at[:19].replace('T', ' ')}",
            f"Изменён: {image.updated_at[:19].replace('T', ' ')}",
            f"Источник: {src_name}",
        ]
        if src_dir:
            meta_lines.append(f"Папка: {src_dir}")
        meta = label("\n".join(meta_lines), "Muted", wrap=True, selectable=True)
        meta.setMinimumWidth(0)
        meta.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        meta.setToolTip(image.source_path or src_name)
        self.detail_layout.addWidget(meta)
        open_btn = make_button("Открыть в редакторе", "open", "primary", icon_size=15)
        open_btn.setToolTip("Извлечь образ из базы в рабочий файл и открыть в редакторе (двойной клик по строке)")
        open_btn.clicked.connect(self._open_entry)
        self.detail_layout.addWidget(open_btn)
        self._detail_meta["open_btn"] = open_btn
        update_btn = make_button("Обновить из открытого SPD", "refresh", "secondary", icon_size=14)
        update_btn.setToolTip("Заменить содержимое записи текущим открытым документом; старая версия останется в истории")
        update_btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        update_btn.clicked.connect(self._update_from_document)
        self.detail_layout.addWidget(update_btn)
        self._detail_meta["update_from_doc_btn"] = update_btn
        row2 = QHBoxLayout()
        row2.setSpacing(6)
        export_btn = make_button("Экспорт SPD…", "export", "secondary", icon_size=14)
        export_btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        export_btn.clicked.connect(self._export_entry)
        row2.addWidget(export_btn, 1)
        dup_btn = make_button("Дублировать", "copy", "secondary", icon_size=14)
        dup_btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        dup_btn.clicked.connect(self._duplicate_entry)
        row2.addWidget(dup_btn, 1)
        self.detail_layout.addLayout(row2)
        row3 = QHBoxLayout()
        row3.setSpacing(6)
        verify_btn = make_button("Проверить SHA/CRC", "check", "ghost", icon_size=14)
        verify_btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        verify_btn.clicked.connect(self._verify_entry)
        row3.addWidget(verify_btn, 1)
        del_btn = make_button("Удалить", "trash", "danger_ghost", icon_size=14)
        del_btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        del_btn.setToolTip("Удалить выбранные записи и всю их историю (необратимо)")
        del_btn.clicked.connect(self._delete_entries)
        row3.addWidget(del_btn, 1)
        self.detail_layout.addLayout(row3)
        self.status_label = label("", "Faint", wrap=True, selectable=True)
        self.detail_layout.addWidget(self.status_label)
        self.detail_layout.addWidget(divider())

        self.detail_layout.addWidget(label("ИСТОРИЯ РЕВИЗИЙ", "CardTitle"))
        self._history = self.library.history(image.id)
        self.history_combo = QComboBox()
        self.history_combo.setToolTip("Ревизии образа: при обновлении содержимого старая версия сохраняется здесь")
        self.history_combo.setMinimumWidth(0)
        self.history_combo.setMinimumContentsLength(10)
        self.history_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.history_combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        for rev in self._history:
            note = f" — {rev.note}" if rev.note else ""
            self.history_combo.addItem(f"r{rev.revision} · {rev.created_at[:16].replace('T', ' ')} · {rev.sha256[:8]}{note}", rev.id)
        self.detail_layout.addWidget(self.history_combo)
        hrow = QHBoxLayout()
        hrow.setSpacing(6)
        restore_btn = make_button("Восстановить", "undo", "secondary", icon_size=14)
        restore_btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        restore_btn.setToolTip("Восстановить выбранную ревизию как новую текущую версию (история не теряется)")
        restore_btn.clicked.connect(self._restore_revision)
        hrow.addWidget(restore_btn)
        exp_rev_btn = make_button("Экспорт версии…", "download", "ghost", icon_size=14)
        exp_rev_btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        exp_rev_btn.clicked.connect(self._export_revision)
        hrow.addWidget(exp_rev_btn)
        self.detail_layout.addLayout(hrow)
        self._detail_meta["restore_btn"] = restore_btn
        self._detail_meta["exp_rev_btn"] = exp_rev_btn
        self.detail_layout.addWidget(label(
            "Примечание: «Обновить из открытого SPD» создаёт новую ревизию. История хранится в той же базе и не удаляется при обновлении.",
            "Faint", wrap=True,
        ))
        self.detail_layout.addStretch(1)
        update_btn.setEnabled(self.host.current_doc is not None)
        self._detail_meta["image"] = full  # type: ignore[assignment]

    # ------------------------------------------------------------------ CRUD actions
    def _current_image(self) -> SpdImage | None:
        return self.library.get(self.selected_id, with_data=True) if self.selected_id is not None else None

    def _apply_metadata(self) -> bool:
        image = self._current_image()
        if image is None:
            return False
        try:
            assert self.name_edit is not None and self.description_edit is not None
            assert self.category_edit is not None and self.tags_edit is not None and self.notes_edit is not None
            self.library.update_metadata(
                image.id,
                name=self.name_edit.text(),
                description=self.description_edit.text(),
                category=self.category_edit.text(),
                tags=self.tags_edit.text(),
                notes=self.notes_edit.toPlainText(),
            )
            self.refresh(image.id)
            self.host.toast("Метаданные записи сохранены", "success")
            return True
        except Exception as exc:
            self.host.show_error("Не удалось сохранить запись", str(exc))
            return False

    def _toggle_favorite(self) -> None:
        image = self._current_image()
        if image is None:
            return
        self.library.set_favorite(image.id)
        self.refresh(image.id)
        self.host.toast("Избранное изменено", "success")

    def _open_entry(self) -> None:
        image = self._current_image()
        if image is None or image.data is None:
            return
        try:
            folder = Path(self.host.data_dir) / "spd_library" / "opened"
            folder.mkdir(parents=True, exist_ok=True)
            safe = self.library._safe_filename(image.name)
            path = folder / f"db_{image.id}_r{image.revision}_{safe}.spd"
            path.write_bytes(image.data)
            self.host.open_paths([str(path)])
            doc = self.host.current_doc
            if doc is not None:
                doc.spd_image_id = image.id
            self.host.toast(f"Открыт образ из базы: {image.name}", "success")
        except Exception as exc:
            self.host.show_error("Не удалось открыть образ", str(exc))

    def _add_from_document(self) -> None:
        doc = self.host.current_doc
        if doc is None:
            self.host.show_error("Нет открытого SPD", "Сначала откройте SPD-файл в редакторе.")
            return
        try:
            data = bytes(doc.file.snapshot())
            base_name = Path(doc.file_name).stem
            category = "Редактор"
            image = self.library.add(
                data, name=base_name, source_file=doc.file_name,
                source_path=str(doc.file.path) if getattr(doc.file, "path", None) else "",
                category=category, notes="Сохранено из редактора DDR5 Timing Studio", change_note="Сохранено из открытого SPD",
            )
            self.refresh(image.id)
            self.host.toast(f"Образ добавлен в базу SPD: «{image.name}»", "success")
        except Exception as exc:
            self.host.show_error("Не удалось добавить образ", str(exc))

    def _update_from_document(self) -> None:
        image = self._current_image()
        doc = self.host.current_doc
        if image is None:
            return
        if doc is None:
            self.host.show_error("Нет открытого SPD", "Сначала откройте SPD-файл в редакторе.")
            return
        data = bytes(doc.file.snapshot())
        changed = data != image.data
        if changed:
            ok = ask_confirm(
                self, "Обновить содержимое записи?",
                f"Заменить содержимое записи «{image.name}» текущим открытым документом «{doc.file_name}»?",
                detail=(
                    f"Текущая ревизия r{image.revision} сохранится в истории. "
                    f"Будет создана новая ревизия r{image.revision + 1}.\n"
                    "Название, теги, заметки и категория записи не изменятся."
                ),
                confirm_text="Создать новую ревизию", danger=False, icon_name="refresh",
            )
            if not ok:
                return
        try:
            updated, was_changed = self.library.update_content(image.id, data, change_note=f"Из открытого документа {doc.file_name}")
            if updated is None:
                raise SpdLibraryError("Запись не найдена.")
            self.refresh(updated.id)
            msg = f"Создана ревизия r{updated.revision}" if was_changed else "Содержимое не изменилось"
            self.status_label.setText(msg + ".")
            self.host.toast(msg, "success")
        except Exception as exc:
            self.host.show_error("Не удалось обновить запись", str(exc))

    def _duplicate_entry(self) -> None:
        if self.selected_id is None:
            return
        try:
            new = self.library.duplicate(self.selected_id)
            if new is None:
                raise SpdLibraryError("Запись не найдена.")
            self.refresh(new.id)
            self.host.toast(f"Создана копия: «{new.name}»", "success")
        except Exception as exc:
            self.host.show_error("Не удалось дублировать запись", str(exc))

    def _delete_entries(self) -> None:
        ids = self._selected_ids() or ([self.selected_id] if self.selected_id is not None else [])
        if not ids:
            return
        names = [self.library.get(i).name for i in ids if self.library.get(i) is not None]
        if not ask_confirm(
            self, "Удалить из базы SPD?",
            f"Удалить {len(ids)} запись(ей) из базы SPD и всю их историю ревизий?",
            detail="Будут удалены: " + ", ".join(f"«{n}»" for n in names[:8]) + ("…" if len(names) > 8 else "") + "\nДействие необратимо. Файлы, уже открытые в редакторе, останутся.",
            confirm_text="Удалить навсегда", danger=True, icon_name="trash",
        ):
            return
        n = self.library.delete_many(ids)
        self.selected_id = None
        self.refresh(None)
        self.host.toast(f"Удалено записей: {n}", "success")

    def _verify_entry(self) -> None:
        image = self._current_image()
        if image is None:
            return
        result = self.library.verify(image.id)
        text = ("Проверка пройдена: SHA-256 и CRC JEDEC/XMP/EXPO корректны." if result.ok else
                "Обнаружены проблемы: " + "; ".join(result.issues or ["неизвестно"]))
        if hasattr(self, "status_label"):
            self.status_label.setText(text)
        if result.ok:
            self.host.toast("Проверка SHA/CRC пройдена", "success")
        else:
            self.host.show_error("Проверка образа не пройдена", text)

    # ------------------------------------------------------------------ export/import
    def _dialog_dir(self) -> str:
        return getattr(self.host, "last_dir", "") or str(Path.home())

    def _export_entry(self) -> None:
        image = self._current_image()
        if image is None:
            return
        safe = self.library._safe_filename(image.name)
        path, _ = QFileDialog.getSaveFileName(self, "Экспорт SPD из базы", str(Path(self._dialog_dir()) / f"{safe}.spd"), "DDR5 SPD (*.spd);;Все файлы (*)")
        if not path:
            return
        try:
            self.library.export_file(image.id, path)
            self.host.last_dir = str(Path(path).parent)
            self.host.toast(f"SPD экспортирован: {Path(path).name}", "success")
        except Exception as exc:
            self.host.show_error("Не удалось экспортировать SPD", str(exc))

    def _export_revision(self) -> None:
        image = self._current_image()
        if image is None or self.history_combo is None:
            return
        hid = self.history_combo.currentData()
        if hid is None:
            return
        data = self.library.revision_data(int(hid))
        if data is None:
            return
        path, _ = QFileDialog.getSaveFileName(self, "Экспорт ревизии SPD", str(Path(self._dialog_dir()) / f"{self.library._safe_filename(image.name)}.spd"), "DDR5 SPD (*.spd);;Все файлы (*)")
        if not path:
            return
        try:
            Path(path).write_bytes(data)
            self.host.last_dir = str(Path(path).parent)
            self.host.toast(f"Ревизия экспортирована: {Path(path).name}", "success")
        except Exception as exc:
            self.host.show_error("Не удалось экспортировать ревизию", str(exc))

    def _import_files(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, "Импорт SPD в базу", self._dialog_dir(), "DDR5 SPD (*.spd *.bin *.rom);;Все файлы (*)")
        if not paths:
            return
        self._run_import(paths)

    def _import_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Импортировать SPD из папки", self._dialog_dir())
        if not folder:
            return
        paths = sorted(p for p in Path(folder).rglob("*") if p.is_file() and p.suffix.lower() in (".spd", ".bin", ".rom"))
        if not paths:
            self.host.show_error("Файлы SPD не найдены", "В выбранной папке нет файлов .spd/.bin/.rom.")
            return
        self._run_import([str(p) for p in paths])

    def _run_import(self, paths: list[str]) -> None:
        report = self.library.import_files(paths)
        self.refresh(None)
        msg = f"Импортировано: {report.added}"
        if report.duplicates:
            msg += f" · дубликатов пропущено: {report.duplicates}"
        if report.errors:
            msg += f" · ошибок: {len(report.errors)}"
        self.host.toast(msg, "success" if report.added else "info")
        if report.errors:
            self.host.show_error("Часть файлов не импортирована", "\n".join(report.errors[:12]))

    def _export_json(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Экспорт базы SPD в JSON", str(Path(self._dialog_dir()) / "DDR5_SPD_library.json"), "JSON (*.json);;Все файлы (*)")
        if not path:
            return
        try:
            self.library.export_json(path)
            self.host.last_dir = str(Path(path).parent)
            self.host.toast(f"База SPD экспортирована: {Path(path).name}", "success")
        except Exception as exc:
            self.host.show_error("Не удалось экспортировать базу", str(exc))

    def _import_json(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Импорт базы SPD из JSON", self._dialog_dir(), "JSON (*.json);;Все файлы (*)")
        if not path:
            return
        try:
            added = self.library.import_json(path)
            self.refresh(None)
            self.host.toast(f"Импортировано записей из JSON: {added}", "success")
        except Exception as exc:
            self.host.show_error("Не удалось импортировать базу", str(exc))

    def _restore_revision(self) -> None:
        image = self._current_image()
        if image is None or self.history_combo is None:
            return
        hid = self.history_combo.currentData()
        if hid is None:
            return
        rev = next((r for r in self._history if r.id == int(hid)), None)
        if rev is None:
            return
        if rev.sha256 == image.sha256:
            self.host.toast("Эта ревизия уже является текущей", "info")
            return
        if not ask_confirm(
            self, "Восстановить ревизию?",
            f"Восстановить ревизию r{rev.revision} для записи «{image.name}»?",
            detail="Текущая версия останется в истории; восстановление создаст новую ревизию с содержимым выбранной.",
            confirm_text="Восстановить", danger=False, icon_name="undo",
        ):
            return
        try:
            updated = self.library.restore_revision(image.id, int(hid))
            if updated is None:
                raise SpdLibraryError("Не удалось восстановить ревизию.")
            self.refresh(updated.id)
            self.host.toast(f"Восстановлена ревизия r{rev.revision}; создана r{updated.revision}", "success")
        except Exception as exc:
            self.host.show_error("Не удалось восстановить ревизию", str(exc))
