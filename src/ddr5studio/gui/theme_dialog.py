"""Галерея тем, создание и редактирование пользовательских тем."""
from __future__ import annotations

import uuid

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QColorDialog,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from . import theme
from .dialogs import BaseDialog, ask_confirm
from .icons import icon
from .widgets import Badge, label, make_button


def _pass_through(widget: QWidget) -> None:
    widget.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)


class ThemeCardButton(QPushButton):
    def __init__(self, item: theme.Theme, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.theme_item = item
        self.setObjectName("ThemeCardButton")
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(96)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setToolTip(f"{item.name} · {item.kind_label}\n{item.description or 'Пользовательская тема'}")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(13, 9, 13, 9)
        lay.setSpacing(3)
        top = QHBoxLayout()
        top.setSpacing(6)
        name = label(item.name, "SectionTitle")
        name.setStyleSheet("font-size: 13px;")
        top.addWidget(name, 1)
        if not item.builtin:
            b = Badge("МОЯ", "info")
            b.setStyleSheet("padding: 1px 6px; font-size: 9px;")
            top.addWidget(b)
        kind = Badge(item.kind_label, "neutral")
        kind.setStyleSheet("padding: 1px 6px; font-size: 9px;")
        top.addWidget(kind)
        lay.addLayout(top)
        desc = label(item.description or "Пользовательская тема", "Faint")
        desc.setStyleSheet("font-size: 10.5px;")
        desc.setText(desc.text()[:58])
        lay.addWidget(desc)
        lay.addSpacing(2)
        sw = QHBoxLayout()
        sw.setSpacing(4)
        for color in theme.theme_swatches(item):
            chip = QLabel()
            chip.setFixedSize(22, 9)
            chip.setStyleSheet(f"background: {color}; border: 1px solid {theme.BORDER_STRONG}; border-radius: 3px;")
            sw.addWidget(chip)
        sw.addStretch(1)
        lay.addLayout(sw)
        for child in self.findChildren(QLabel):
            _pass_through(child)


class ThemeGalleryDialog(BaseDialog):
    def __init__(self, parent: QWidget | None, manager: theme.ThemeManager, current_theme_id: str | None = None) -> None:
        super().__init__(
            parent,
            "Оформление",
            "10 встроенных тем: 5 светлых и 5 тёмных. Можно создать собственные цветовые схемы.",
            "palette",
            theme.ACCENT,
        )
        self.manager = manager
        self.card.setMinimumWidth(760)
        self.theme_buttons: dict[str, ThemeCardButton] = {}
        self.selected_id: str | None = None
        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setFixedHeight(530)
        self._host = QWidget()
        self._grid = QGridLayout(self._host)
        self._grid.setContentsMargins(0, 0, 6, 0)
        self._grid.setHorizontalSpacing(9)
        self._grid.setVerticalSpacing(9)
        self._grid.setColumnStretch(0, 1)
        self._grid.setColumnStretch(1, 1)
        self._scroll.setWidget(self._host)
        self.body.addWidget(self._scroll)

        self.manage_row = QHBoxLayout()
        self.manage_row.setSpacing(6)
        self.create_btn = make_button("Создать тему", "plus", "secondary")
        self.create_btn.setToolTip("Создать пользовательскую тему на основе выбранной")
        self.create_btn.clicked.connect(self._create_theme)
        self.edit_btn = make_button("Изменить", "edit", "secondary")
        self.edit_btn.setToolTip("Изменить выбранную пользовательскую тему")
        self.edit_btn.clicked.connect(self._edit_theme)
        self.delete_btn = make_button("Удалить", "trash", "danger_ghost")
        self.delete_btn.setToolTip("Удалить выбранную пользовательскую тему")
        self.delete_btn.clicked.connect(self._delete_theme)
        self.manage_row.addWidget(self.create_btn)
        self.manage_row.addWidget(self.edit_btn)
        self.manage_row.addWidget(self.delete_btn)
        self.manage_row.addStretch(1)
        self.body.addLayout(self.manage_row)

        self.add_footer_stretch()
        cancel = make_button("Отмена", kind="secondary")
        cancel.clicked.connect(self.reject)
        self.apply_btn = make_button("Применить тему", "check", "primary")
        self.apply_btn.clicked.connect(self.accept)
        self.footer.addWidget(cancel)
        self.footer.addWidget(self.apply_btn)
        self._fill_cards(current_theme_id or theme.DEFAULT_THEME_ID)

    def _fill_cards(self, select_id: str) -> None:
        while self._grid.count():
            item = self._grid.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        self.theme_buttons = {}
        items = self.manager.all()
        # Сначала светлые, затем тёмные; пользовательские — в конце.
        light = [t for t in items if t.kind == "light"]
        dark = [t for t in items if t.kind == "dark"]
        ordered = light + dark
        for i, item in enumerate(ordered):
            btn = ThemeCardButton(item, self._host)
            btn.clicked.connect(lambda checked=False, tid=item.id: self._select(tid))
            self._grid.addWidget(btn, i // 2, i % 2)
            self.theme_buttons[item.id] = btn
        if select_id not in self.theme_buttons:
            select_id = theme.DEFAULT_THEME_ID
        self._select(select_id)

    def _select(self, theme_id: str) -> None:
        self.selected_id = theme_id
        for tid, btn in self.theme_buttons.items():
            btn.setChecked(tid == theme_id)
        item = self.manager.get(theme_id)
        is_custom = bool(item is not None and not item.builtin)
        self.edit_btn.setEnabled(is_custom)
        self.delete_btn.setEnabled(is_custom)
        self.edit_btn.setToolTip(
            "Изменить выбранную пользовательскую тему" if is_custom
            else "Встроенную тему нельзя изменить — нажмите «Создать тему», чтобы сделать свою"
        )

    @property
    def selected_theme(self) -> theme.Theme | None:
        return self.manager.get(self.selected_id)

    def _create_theme(self) -> None:
        base = self.selected_theme or self.manager.default()
        dlg = ThemeEditorDialog(self, self.manager, base_theme=base, existing=None)
        if dlg.exec() == QDialog.DialogCode.Accepted and dlg.result_theme is not None:
            self.selected_id = dlg.result_theme.id
            self.accept()

    def _edit_theme(self) -> None:
        item = self.selected_theme
        if item is None or item.builtin:
            return
        dlg = ThemeEditorDialog(self, self.manager, base_theme=item, existing=item)
        if dlg.exec() == QDialog.DialogCode.Accepted and dlg.result_theme is not None:
            self.selected_id = dlg.result_theme.id
            self.accept()

    def _delete_theme(self) -> None:
        item = self.selected_theme
        if item is None or item.builtin:
            return
        if not ask_confirm(
            self,
            "Удалить пользовательскую тему?",
            f"Тема «{item.name}» будет удалена из списка оформления.",
            detail="Встроенные темы и профили SPD это не затрагивает.",
            confirm_text="Удалить тему",
            danger=True,
            icon_name="trash",
        ):
            return
        self.manager.delete_custom(item.id)
        self._fill_cards(theme.DEFAULT_THEME_ID)


class ThemeEditorDialog(BaseDialog):
    def __init__(
        self,
        parent: QWidget | None,
        manager: theme.ThemeManager,
        base_theme: theme.Theme,
        existing: theme.Theme | None = None,
    ) -> None:
        self.manager = manager
        self.existing = existing
        editing = existing is not None
        super().__init__(
            parent,
            "Изменить тему" if editing else "Новая тема",
            "Задайте название и основные цвета. Остальные оттенки интерфейса будут рассчитаны автоматически.",
            "palette",
            theme.ACCENT,
        )
        self.card.setMinimumWidth(720)
        self.result_theme: theme.Theme | None = None
        self.kind = existing.kind if existing else base_theme.kind
        self.seeds: dict[str, str] = {
            k: theme.normalize_hex((existing or base_theme).seeds.get(k, "#808080")) for k in theme.CUSTOM_SEED_KEYS
        }
        self.name_edit = QLineEdit(existing.name if existing else f"Моя тема · {base_theme.name}")
        self.name_edit.setMaxLength(48)
        self.name_edit.setPlaceholderText("Название темы")
        self.name_edit.textChanged.connect(self._refresh_preview)
        name_row = QHBoxLayout()
        name_row.addWidget(label("Название", "FieldLabel"))
        name_row.addWidget(self.name_edit, 1)
        self.body.addLayout(name_row)

        kind_row = QHBoxLayout()
        kind_row.setSpacing(8)
        kind_row.addWidget(label("Тип", "FieldLabel"))
        self.kind_buttons: dict[str, QPushButton] = {}
        for k, text in (("light", "Светлая"), ("dark", "Тёмная")):
            b = QPushButton(text)
            b.setObjectName("SegmentBtn")
            b.setCheckable(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda checked=False, kk=k: self._set_kind(kk))
            self.kind_buttons[k] = b
            kind_row.addWidget(b)
        kind_row.addStretch(1)
        self.body.addLayout(kind_row)
        self._set_kind(self.kind)

        self.color_buttons: dict[str, QPushButton] = {}
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(8)
        for i, key in enumerate(theme.CUSTOM_SEED_KEYS):
            cell = QHBoxLayout()
            cell.setSpacing(6)
            caption = label(theme.SEED_LABELS.get(key, key), "FieldLabel")
            caption.setMinimumWidth(140)
            cell.addWidget(caption, 1)
            btn = QPushButton(self.seeds[key])
            btn.setObjectName("ColorButton")
            btn.setFixedWidth(112)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setToolTip(f"Выбрать цвет: {theme.SEED_LABELS.get(key, key)}")
            btn.clicked.connect(lambda checked=False, kk=key: self._pick_color(kk))
            self.color_buttons[key] = btn
            cell.addWidget(btn)
            holder = QWidget()
            holder.setLayout(cell)
            cell.setContentsMargins(0, 0, 0, 0)
            grid.addWidget(holder, i // 2, i % 2)
            self._paint_color_button(key)
        self.body.addLayout(grid)

        self.preview_box = QFrame()
        self.preview_box.setObjectName("CardFlat")
        pv = QVBoxLayout(self.preview_box)
        pv.setContentsMargins(12, 9, 12, 9)
        pv.setSpacing(6)
        self.preview_title = label("Предпросмотр палитры", "MetricLabel")
        pv.addWidget(self.preview_title)
        self.preview_swatches = QHBoxLayout()
        self.preview_swatches.setSpacing(6)
        pv.addLayout(self.preview_swatches)
        self.body.addWidget(self.preview_box)
        self.error_label = label("", "SectionHint")
        self.error_label.setStyleSheet(f"color: {theme.ERROR};")
        self.body.addWidget(self.error_label)

        self.add_footer_stretch()
        cancel = make_button("Отмена", kind="secondary")
        cancel.clicked.connect(self.reject)
        save = make_button("Сохранить тему", "check", "primary")
        save.setDefault(True)
        save.clicked.connect(self._save)
        self.footer.addWidget(cancel)
        self.footer.addWidget(save)
        self._refresh_preview()

    def _set_kind(self, kind: str) -> None:
        self.kind = kind if kind in ("light", "dark") else "light"
        for k, b in self.kind_buttons.items():
            b.setChecked(k == self.kind)
        self._refresh_preview()

    def _themes_for_preview(self) -> theme.Theme:
        tid = self.existing.id if self.existing else "custom-preview"
        name = self.name_edit.text().strip() or "Предпросмотр"
        return theme.Theme(tid, name, self.kind, dict(self.seeds), builtin=False)

    def _paint_color_button(self, key: str) -> None:
        color = self.seeds[key]
        btn = self.color_buttons[key]
        btn.setText(color)
        btn.setStyleSheet(
            f"QPushButton#ColorButton {{ background: {color}; color: {theme.contrast_text(color)}; "
            f"border: 1px solid {theme.BORDER_STRONG}; border-radius: 8px; padding: 5px 10px; "
            f"font-family: 'Cascadia Mono', 'Consolas'; font-weight: 700; min-height: 28px; }}"
        )

    def _pick_color(self, key: str) -> None:
        chosen = QColorDialog.getColor(QColor(self.seeds[key]), self, f"Цвет: {theme.SEED_LABELS.get(key, key)}")
        if not chosen.isValid():
            return
        self.seeds[key] = theme.normalize_hex(chosen.name())
        self._paint_color_button(key)
        self._refresh_preview()

    def _refresh_preview(self, *_args) -> None:
        if not hasattr(self, "preview_swatches"):
            return
        preview = theme.palette_for(self._themes_for_preview())
        while self.preview_swatches.count():
            item = self.preview_swatches.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        swatches = [
            ("Фон", preview["bg"]),
            ("Поверхность", preview["surface"]),
            ("Акцент", preview["accent"]),
            ("Текст", preview["text"]),
            ("XMP", preview["xmp"]),
            ("EXPO", preview["expo"]),
        ]
        for caption, color in swatches:
            chip = QLabel(caption)
            chip.setAlignment(Qt.AlignmentFlag.AlignCenter)
            chip.setMinimumHeight(29)
            chip.setStyleSheet(
                f"background: {color}; color: {theme.contrast_text(color)}; border: 1px solid {theme.BORDER_STRONG}; "
                "border-radius: 6px; font-size: 10px; font-weight: 600;"
            )
            self.preview_swatches.addWidget(chip, 1)

    def _save(self) -> None:
        name = self.name_edit.text().strip()
        if not name:
            self.error_label.setText("Введите название темы.")
            self.name_edit.setFocus()
            return
        try:
            tid = self.existing.id if self.existing else "custom-" + uuid.uuid4().hex[:10]
            candidate = theme.Theme(tid, name, self.kind, dict(self.seeds), builtin=False)
            self.result_theme = self.manager.save_custom(candidate)
        except Exception as exc:
            self.error_label.setText(str(exc))
            return
        self.accept()
