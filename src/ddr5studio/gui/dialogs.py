"""Диалоги мастера копирования/переноса, создания профиля и подтверждений."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ..core.constants import (
    ALL_SLOTS,
    EXPO_SLOTS,
    MAX_SPEED,
    MIN_SPEED,
    SPEED_PRESETS,
    XMP_SLOTS,
    SlotId,
    is_xmp_slot_blocked_by_expo,
)
from ..core.model import Profile
from ..core.spd import SpdFile, plan_transfer
from ..core.timing import MODE_PRESERVE_NS, make_template_profile
from . import theme
from .icons import icon
from .widgets import Badge, HBox, VBox, apply_shadow, divider, label, make_button, repolish


def _pass_through(widget: QWidget) -> None:
    widget.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)


class BaseDialog(QDialog):
    def __init__(
        self,
        parent: QWidget | None,
        title: str,
        subtitle: str = "",
        icon_name: str = "swap",
        icon_color: str = theme.ACCENT,
    ) -> None:
        super().__init__(parent)
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setModal(True)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(26, 26, 26, 26)
        self.card = QFrame()
        self.card.setObjectName("DialogCard")
        self.card.setMinimumWidth(620)
        apply_shadow(self.card, blur=44, y_offset=10, alpha=150)
        outer.addWidget(self.card)
        self.root = QVBoxLayout(self.card)
        self.root.setContentsMargins(26, 22, 26, 22)
        self.root.setSpacing(14)

        head = QHBoxLayout()
        head.setSpacing(12)
        ic = QLabel()
        ic.setFixedSize(38, 38)
        ic.setAlignment(Qt.AlignmentFlag.AlignCenter)
        ic.setPixmap(icon(icon_name, icon_color, 24).pixmap(24, 24))
        ic.setObjectName("DialogIconBox")
        head.addWidget(ic, 0, Qt.AlignmentFlag.AlignTop)
        titles = QVBoxLayout()
        titles.setSpacing(2)
        self.title_label = label(title, "PageTitle")
        self.title_label.setStyleSheet("font-size: 21px;")
        titles.addWidget(self.title_label)
        if subtitle:
            self.subtitle_label = label(subtitle, "PageSubtitle", wrap=True)
            self.subtitle_label.setMaximumWidth(560)
            titles.addWidget(self.subtitle_label)
        head.addLayout(titles, 1)
        close_btn = QPushButton()
        close_btn.setObjectName("IconBtn")
        close_btn.setIcon(icon("close", theme.MUTED, 17))
        close_btn.setFixedSize(32, 32)
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.setToolTip("Закрыть")
        close_btn.clicked.connect(self.reject)
        head.addWidget(close_btn, 0, Qt.AlignmentFlag.AlignTop)
        self.root.addLayout(head)
        self.body = QVBoxLayout()
        self.body.setSpacing(12)
        self.root.addLayout(self.body)
        self.footer = QHBoxLayout()
        self.footer.setSpacing(8)
        self.root.addLayout(self.footer)

    def add_footer_stretch(self) -> None:
        self.footer.addStretch(1)


class ConfirmDialog(BaseDialog):
    def __init__(
        self,
        parent: QWidget | None,
        title: str,
        message: str,
        *,
        detail: str = "",
        confirm_text: str = "Подтвердить",
        cancel_text: str = "Отмена",
        danger: bool = False,
        icon_name: str = "warning",
        icon_color: str | None = None,
    ) -> None:
        super().__init__(
            parent,
            title,
            "",
            icon_name,
            icon_color or (theme.ERROR if danger else theme.WARNING),
        )
        self.card.setMinimumWidth(540)
        msg = label(message, wrap=True)
        msg.setStyleSheet(f"font-size: 14px; color: {theme.TEXT}; line-height: 1.35;")
        self.body.addWidget(msg)
        if detail:
            box = QFrame()
            box.setObjectName("InfoBanner")
            bl = QVBoxLayout(box)
            bl.setContentsMargins(12, 10, 12, 10)
            d = label(detail, "SectionHint", wrap=True)
            d.setStyleSheet(f"color: {theme.TEXT_SOFT}; font-size: 12px;")
            bl.addWidget(d)
            self.body.addWidget(box)
        self.add_footer_stretch()
        cancel = make_button(cancel_text, kind="secondary")
        cancel.clicked.connect(self.reject)
        ok = make_button(confirm_text, "trash" if danger else "check", "danger" if danger else "primary")
        ok.setDefault(True)
        ok.clicked.connect(self.accept)
        self.footer.addWidget(cancel)
        self.footer.addWidget(ok)


def ask_confirm(
    parent: QWidget | None,
    title: str,
    message: str,
    *,
    detail: str = "",
    confirm_text: str = "Подтвердить",
    danger: bool = False,
    icon_name: str = "warning",
) -> bool:
    dlg = ConfirmDialog(
        parent,
        title,
        message,
        detail=detail,
        confirm_text=confirm_text,
        danger=danger,
        icon_name=icon_name,
    )
    return dlg.exec() == QDialog.DialogCode.Accepted


class SaveChangesDialog(BaseDialog):
    def __init__(self, parent: QWidget | None, file_name: str) -> None:
        super().__init__(
            parent,
            "Сохранить изменения?",
            file_name,
            "save",
            theme.WARNING,
        )
        self.card.setMinimumWidth(560)
        self.choice = "cancel"
        msg = label(
            f"Файл «{file_name}» изменён, но ещё не записан на диск.\n"
            "Если закрыть его без сохранения, внесённые правки будут потеряны.",
            wrap=True,
        )
        msg.setStyleSheet(f"font-size: 14px; color: {theme.TEXT};")
        self.body.addWidget(msg)
        self.add_footer_stretch()
        cancel = make_button("Отмена", kind="secondary")
        cancel.clicked.connect(self.reject)
        discard = make_button("Не сохранять", "trash", "danger_ghost")
        discard.clicked.connect(self._discard)
        save = make_button("Сохранить", "save", "primary")
        save.setDefault(True)
        save.clicked.connect(self._save)
        self.footer.addWidget(cancel)
        self.footer.addWidget(discard)
        self.footer.addWidget(save)

    def _discard(self) -> None:
        self.choice = "discard"
        self.accept()

    def _save(self) -> None:
        self.choice = "save"
        self.accept()


def ask_save_changes(parent: QWidget | None, file_name: str) -> str:
    dlg = SaveChangesDialog(parent, file_name)
    dlg.exec()
    return dlg.choice


def show_error_dialog(parent: QWidget | None, title: str, message: str) -> None:
    dlg = BaseDialog(parent, title, "", "warning", theme.ERROR)
    dlg.card.setMinimumWidth(560)
    msg = label(message, wrap=True)
    msg.setStyleSheet(f"font-size: 14px; color: {theme.TEXT};")
    msg.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    dlg.body.addWidget(msg)
    dlg.add_footer_stretch()
    ok = make_button("Понятно", "check", "primary")
    ok.setDefault(True)
    ok.clicked.connect(dlg.accept)
    dlg.footer.addWidget(ok)
    dlg.exec()


@dataclass
class TransferOption:
    doc: SpdFile
    slot: SlotId
    was_occupied: bool
    existing_name: str | None


class TransferDialog(BaseDialog):
    """Мастер «Копировать» / «Перенести» с выбором слота и конвертацией."""

    def __init__(
        self,
        parent: QWidget | None,
        docs: list[SpdFile],
        source_doc: SpdFile,
        source_slot: SlotId,
        move: bool = False,
    ) -> None:
        self.source_doc = source_doc
        self.source_slot = source_slot
        self.move = move
        self.docs = docs
        self.options: list[TransferOption] = []
        self.buttons: list[QPushButton] = []
        self.selected_index: int | None = None
        src = source_doc.get_profile(source_slot)
        if src is None:
            raise ValueError("Исходный профиль отсутствует")
        super().__init__(
            parent,
            "Перенести профиль" if move else "Копировать профиль",
            f"{src.display_name}  ·  {src.data_rate} MT/s  ·  CL {src.cl_ticks}",
            "move" if move else "copy",
            theme.XMP if src.fmt == "xmp" else theme.EXPO,
        )
        self.card.setMinimumWidth(680)

        # Карточка источника
        source_card = QFrame()
        source_card.setObjectName("CardFlat")
        sl = QHBoxLayout(source_card)
        sl.setContentsMargins(13, 10, 13, 10)
        sl.setSpacing(10)
        badge = Badge(src.slot.format_label, src.fmt)
        sl.addWidget(badge)
        info = QVBoxLayout()
        info.setSpacing(1)
        info.addWidget(label(f"Источник: {source_doc.file_name} · {src.slot.label}", "SectionTitle"))
        info.addWidget(label(f"{src.display_name}  ·  {src.data_rate} MT/s  ·  CL {src.cl_ticks}  ·  {src.cl_ns:.2f} нс", "SectionHint"))
        sl.addLayout(info, 1)
        self.body.addWidget(source_card)

        self.body.addWidget(label("КУДА ПЕРЕНЕСТИ" if move else "КУДА СКОПИРОВАТЬ", "MetricLabel"))

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setMaximumHeight(352)
        self._options_host = QWidget()
        self._options_layout = QVBoxLayout(self._options_host)
        self._options_layout.setContentsMargins(0, 0, 6, 0)
        self._options_layout.setSpacing(6)
        self._build_options()
        self._options_layout.addStretch(1)
        scroll.setWidget(self._options_host)
        # QScrollArea с widgetResizable сам почти не запрашивает высоту по
        # содержимому, поэтому задаём её явно (с запасом на заголовки групп).
        groups = getattr(self, "_group_count", 1)
        desired = len(self.options) * 62 + groups * 28 + 8
        scroll.setFixedHeight(min(360, max(154, desired)))
        self.body.addWidget(scroll)

        self.preview_box = QFrame()
        self.preview_box.setObjectName("InfoBanner")
        pl = QVBoxLayout(self.preview_box)
        pl.setContentsMargins(12, 9, 12, 9)
        pl.setSpacing(4)
        self.preview_title = label("", "SectionTitle")
        self.preview_text = label("", "SectionHint", wrap=True)
        self.preview_text.setStyleSheet(f"color: {theme.TEXT_SOFT}; line-height: 1.35;")
        pl.addWidget(self.preview_title)
        pl.addWidget(self.preview_text)
        self.body.addWidget(self.preview_box)

        self.add_footer_stretch()
        cancel = make_button("Отмена", kind="secondary")
        cancel.clicked.connect(self.reject)
        self.ok_button = make_button(
            "Перенести" if move else "Копировать",
            "move" if move else "copy",
            "primary",
        )
        self.ok_button.setEnabled(False)
        self.ok_button.clicked.connect(self.accept)
        self.footer.addWidget(cancel)
        self.footer.addWidget(self.ok_button)
        if self.buttons:
            self._select(0)

    def _build_options(self) -> None:
        self._group_count = 0
        for doc in self.docs:
            candidates: list[TransferOption] = []
            for slot in ALL_SLOTS:
                if doc is self.source_doc and slot == self.source_slot:
                    continue
                status = doc.slot_status(slot)
                if status == "blocked":
                    continue
                existing = doc.get_profile(slot)
                candidates.append(
                    TransferOption(
                        doc=doc,
                        slot=slot,
                        was_occupied=existing is not None,
                        existing_name=existing.display_name if existing else None,
                    )
                )
            if not candidates:
                continue
            self._group_count += 1
            head = QHBoxLayout()
            head.setContentsMargins(2, 5, 2, 0)
            head.setSpacing(7)
            head.addWidget(QLabel())
            file_icon = QLabel()
            file_icon.setPixmap(icon("file", theme.MUTED, 14).pixmap(14, 14))
            head.addWidget(file_icon)
            caption = "ЭТОТ ФАЙЛ" if doc is self.source_doc else "ДРУГОЙ ОТКРЫТЫЙ SPD"
            lbl = label(f"{caption}  ·  {doc.file_name}", "MetricLabel")
            lbl.setProperty("doc", doc.file_name)
            head.addWidget(lbl)
            if doc is self.source_doc:
                head.addWidget(label("текущий", "Faint"))
            head.addStretch(1)
            self._options_layout.addLayout(head)
            for opt in candidates:
                self.options.append(opt)
                idx = len(self.options) - 1
                btn = self._make_option_button(idx, opt)
                self.buttons.append(btn)
                self._options_layout.addWidget(btn)

    def _make_option_button(self, idx: int, opt: TransferOption) -> QPushButton:
        src = self.source_doc.get_profile(self.source_slot)
        assert src is not None
        btn = QPushButton()
        btn.setObjectName("DestButton")
        btn.setCheckable(True)
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.setMinimumHeight(56)
        btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        lay = QHBoxLayout(btn)
        lay.setContentsMargins(12, 7, 12, 7)
        lay.setSpacing(10)
        badge = Badge("XMP 3.0" if opt.slot.fmt == "xmp" else "EXPO", opt.slot.fmt)
        badge.setMinimumWidth(62)
        lay.addWidget(badge)
        text_col = QVBoxLayout()
        text_col.setSpacing(1)
        top = label(opt.slot.label, "SlotName")
        _pass_through(top)
        text_col.addWidget(top)
        converted = src.fmt != opt.slot.fmt
        parts: list[str] = []
        if opt.was_occupied:
            parts.append(f"Заменить: {opt.existing_name}")
        else:
            parts.append("Свободный слот")
        if converted:
            parts.append(f"конвертация {src.fmt.upper()} → {opt.slot.fmt.upper()}")
        elif opt.slot.fmt != src.fmt:
            parts.append("другой формат")
        if opt.slot.fmt == "expo" and not opt.doc.expo_present:
            conflicts = [
                s.label
                for s in (SlotId("xmp", 3), SlotId("xmp", 4))
                if opt.doc.get_profile(s) is not None
            ]
            if conflicts:
                parts.append("освободит " + ", ".join(conflicts))
        sub = label("  ·  ".join(parts), "SlotMeta")
        sub.setStyleSheet(
            f"color: {theme.WARNING};" if opt.was_occupied else (f"color: {theme.INFO};" if converted else f"color: {theme.MUTED};")
        )
        _pass_through(sub)
        text_col.addWidget(sub)
        lay.addLayout(text_col, 1)
        self._radio_labels = getattr(self, "_radio_labels", {})
        radio = label("○", "Muted")
        radio.setStyleSheet(f"font-size: 18px; color: {theme.FAINT};")
        radio.setFixedWidth(20)
        radio.setAlignment(Qt.AlignmentFlag.AlignCenter)
        _pass_through(radio)
        self._radio_labels[idx] = radio
        lay.addWidget(radio)
        for child in btn.findChildren(QLabel):
            _pass_through(child)
        btn.clicked.connect(lambda checked=False, i=idx: self._select(i))
        return btn

    def _select(self, index: int) -> None:
        if not 0 <= index < len(self.options):
            return
        self.selected_index = index
        for i, btn in enumerate(self.buttons):
            btn.setChecked(i == index)
            radio = self._radio_labels.get(i)
            if radio is not None:
                if i == index:
                    radio.setText("●")
                    radio.setStyleSheet(f"font-size: 18px; color: {theme.ACCENT};")
                else:
                    radio.setText("○")
                    radio.setStyleSheet(f"font-size: 18px; color: {theme.FAINT};")
        self._refresh_preview()

    def _refresh_preview(self) -> None:
        if self.selected_index is None:
            return
        opt = self.options[self.selected_index]
        try:
            preview = plan_transfer(self.source_doc, self.source_slot, opt.doc, opt.slot, move=self.move)
        except Exception as exc:
            self.preview_title.setText("Операция недоступна")
            self.preview_text.setText(str(exc))
            self.preview_box.setObjectName("DangerBanner")
            repolish(self.preview_box)
            self.ok_button.setEnabled(False)
            return
        self.ok_button.setEnabled(True)
        self.preview_box.setObjectName("WarnBanner" if preview.converted or preview.removed or (preview.replaced_name and not preview.converted) else "InfoBanner")
        repolish(self.preview_box)
        self.preview_title.setText(
            f"{'Перенос' if self.move else 'Копирование'} → {opt.doc.file_name} · {opt.slot.label}"
        )
        lines = list(preview.warnings)
        if preview.replaced_name:
            lines.insert(0, f"Целевой слот занят: будет заменён профиль «{preview.replaced_name}».")
        if not opt.was_occupied and not preview.removed:
            lines.insert(0, "Целевой слот свободен.")
        self.preview_text.setText("\n".join("• " + line for line in lines))

    @property
    def result_option(self) -> TransferOption | None:
        return self.options[self.selected_index] if self.selected_index is not None else None


class NewProfileDialog(BaseDialog):
    """Создание нового типового XMP/EXPO профиля в свободном слоте."""

    def __init__(
        self,
        parent: QWidget | None,
        doc: SpdFile,
        preferred_slot: SlotId | None = None,
    ) -> None:
        super().__init__(
            parent,
            "Новый профиль",
            "Готовая отправная точка. Тайминги можно детально настроить сразу после создания.",
            "plus",
            theme.ACCENT,
        )
        self.doc = doc
        self.card.setMinimumWidth(600)
        self.preferred_slot = preferred_slot
        form = QVBoxLayout()
        form.setSpacing(6)
        form.addWidget(label("ФОРМАТ", "MetricLabel"))
        fmt_row = QHBoxLayout()
        fmt_row.setSpacing(8)
        self.fmt_group = QButtonGroup(self)
        self.fmt_group.setExclusive(True)
        self.fmt_buttons: dict[str, QPushButton] = {}
        for fmt, text in (("xmp", "  XMP 3.0"), ("expo", "  AMD EXPO")):
            b = make_button(text, "star" if fmt == "xmp" else "zap", "segment", icon_color=theme.fmt_color(fmt))
            b.setCheckable(True)
            b.setMinimumHeight(42)
            b.setStyleSheet("text-align: left; padding-left: 12px;")
            b.clicked.connect(lambda checked=False, f=fmt: self._set_format(f))
            fmt_row.addWidget(b, 1)
            self.fmt_buttons[fmt] = b
        form.addLayout(fmt_row)
        form.addSpacing(6)
        form.addWidget(label("ЧАСТОТА ДАННЫХ", "MetricLabel"))
        self.rate_combo = QComboBox()
        self.rate_combo.setEditable(True)
        self.rate_combo.addItems([str(x) for x in SPEED_PRESETS if x >= 5200])
        self.rate_combo.setCurrentText("6000")
        self.rate_combo.lineEdit().setAlignment(Qt.AlignmentFlag.AlignRight)
        self.rate_combo.lineEdit().setPlaceholderText("6000 MT/s")
        self.rate_combo.currentTextChanged.connect(self._refresh_preview)
        form.addWidget(self.rate_combo)
        form.addSpacing(6)
        form.addWidget(label("СЛОТ НАЗНАЧЕНИЯ", "MetricLabel"))
        self.slot_combo = QComboBox()
        self.slot_combo.currentIndexChanged.connect(self._refresh_preview)
        form.addWidget(self.slot_combo)
        self.body.addLayout(form)
        self.warning_label = label("", "SectionHint", wrap=True)
        self.warning_label.setStyleSheet(f"color: {theme.WARNING};")
        self.body.addWidget(self.warning_label)
        self.preview_box = QFrame()
        self.preview_box.setObjectName("InfoBanner")
        pl = QVBoxLayout(self.preview_box)
        pl.setContentsMargins(12, 9, 12, 9)
        pl.setSpacing(3)
        self.preview_title = label("", "SectionTitle")
        self.preview_text = label("", "SectionHint", wrap=True)
        pl.addWidget(self.preview_title)
        pl.addWidget(self.preview_text)
        self.body.addWidget(self.preview_box)
        self.add_footer_stretch()
        cancel = make_button("Отмена", kind="secondary")
        cancel.clicked.connect(self.reject)
        self.ok_button = make_button("Создать профиль", "plus", "primary")
        self.ok_button.clicked.connect(self.accept)
        self.footer.addWidget(cancel)
        self.footer.addWidget(self.ok_button)
        initial_fmt = "xmp"
        if preferred_slot is not None:
            initial_fmt = preferred_slot.fmt
        elif doc.expo_present and not self._empty_slots("xmp"):
            initial_fmt = "expo"
        self._set_format(initial_fmt, preferred_slot=preferred_slot)

    def _empty_slots(self, fmt: str) -> list[SlotId]:
        slots = XMP_SLOTS if fmt == "xmp" else EXPO_SLOTS
        result: list[SlotId] = []
        for slot in slots:
            if is_xmp_slot_blocked_by_expo(slot, self.doc.expo_present):
                continue
            if self.doc.get_profile(slot) is None:
                # Для EXPO слот доступен, даже если придётся убрать XMP3/4.
                result.append(slot)
        return result

    def _set_format(self, fmt: str, preferred_slot: SlotId | None = None) -> None:
        self.format = fmt
        for f, b in self.fmt_buttons.items():
            b.setChecked(f == fmt)
        current = preferred_slot or self.selected_slot
        slots = self._empty_slots(fmt)
        self.slot_combo.blockSignals(True)
        self.slot_combo.clear()
        for s in slots:
            existing = self.doc.get_profile(s)
            self.slot_combo.addItem(s.label, s.key)
        if current is not None and current.fmt == fmt:
            idx = self.slot_combo.findData(current.key)
            if idx >= 0:
                self.slot_combo.setCurrentIndex(idx)
        self.slot_combo.blockSignals(False)
        self._refresh_preview()

    @property
    def selected_slot(self) -> SlotId | None:
        key = self.slot_combo.currentData()
        if not key:
            return None
        return next((s for s in ALL_SLOTS if s.key == key), None)

    @property
    def rate_mt(self) -> int | None:
        try:
            value = int(self.rate_combo.currentText().strip().split()[0])
        except Exception:
            return None
        return value

    def _refresh_preview(self, *_args) -> None:
        slot = self.selected_slot
        rate = self.rate_mt
        warnings: list[str] = []
        if slot is None:
            self.preview_title.setText("Нет свободных слотов этого формата")
            self.preview_text.setText(
                "Выберите другой формат или освободите слот. Можно также перенести существующий профиль."
            )
            self.warning_label.setText("")
            self.ok_button.setEnabled(False)
            return
        if rate is None or not MIN_SPEED <= rate <= MAX_SPEED:
            self.preview_title.setText("Проверьте частоту")
            self.preview_text.setText(f"Введите целое число от {MIN_SPEED} до {MAX_SPEED} MT/s, например 6000.")
            self.warning_label.setText("")
            self.ok_button.setEnabled(False)
            return
        try:
            p = make_template_profile(self.format, rate, slot)
        except Exception as exc:
            self.preview_text.setText(str(exc))
            self.ok_button.setEnabled(False)
            return
        self.warning_label.setText("")
        if self.format == "xmp":
            self.preview_title.setText(
                f"{slot.label}  ·  {p.data_rate} MT/s  ·  CL {p.cl_ticks}  ·  {p.cl_ns:.2f} нс"
            )
            self.preview_text.setText(
                "Будет создан заголовок XMP 3.0 (если его нет) и профиль с маской CL. "
                "Типовые тайминги: 30-38-38-96 в пересчёте от DDR5-6000, VDD/VDDQ 1.35 В.\n"
                "Это ориентир для ручной доводки, а не гарантия стабильности на вашем модуле."
            )
        else:
            self.preview_title.setText(
                f"{slot.label}  ·  {p.data_rate} MT/s  ·  расчётный CL {p.cl_ticks}  ·  {p.cl_ns:.2f} нс"
            )
            self.preview_text.setText(
                "Будет создан блок EXPO (если его нет) и профиль с типовыми таймингами "
                "30-38-38-96 в пересчёте от DDR5-6000, VDD/VDDQ 1.35 В.\n"
                "EXPO не хранит имя и маску CL: они вычисляются из tAA/tCK."
            )
            if not self.doc.expo_present:
                conflicts = [
                    s.label for s in (SlotId("xmp", 3), SlotId("xmp", 4)) if self.doc.get_profile(s) is not None
                ]
                if conflicts:
                    warnings.append("Внимание: для создания EXPO будут удалены " + ", ".join(conflicts) + ".")
        self.warning_label.setText("\n".join(warnings))
        self.ok_button.setEnabled(True)
