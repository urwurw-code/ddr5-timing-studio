"""Небольшие переиспользуемые виджеты DDR5 Timing Studio."""
from __future__ import annotations

from typing import Callable

from PySide6.QtCore import (
    Property,
    QEasingCurve,
    QPointF,
    QPropertyAnimation,
    QRectF,
    QSize,
    Qt,
    Signal,
)
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractButton,
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ..core.constants import TIMING_BY_KEY
from ..core.model import Profile
from ..core.units import approximate_latency_ns
from . import theme
from .icons import icon


def label(
    text: str = "",
    object_name: str | None = None,
    *,
    wrap: bool = False,
    selectable: bool = False,
    alignment: Qt.AlignmentFlag | None = None,
) -> QLabel:
    lbl = QLabel(text)
    if object_name:
        lbl.setObjectName(object_name)
    lbl.setWordWrap(wrap)
    if selectable:
        lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    if alignment is not None:
        lbl.setAlignment(alignment)
    return lbl


def repolish(widget: QWidget) -> None:
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)
    widget.update()


def make_button(
    text: str,
    icon_name: str | None = None,
    kind: str = "secondary",
    *,
    icon_color: str | None = None,
    icon_size: int = 16,
    tooltip: str | None = None,
    parent: QWidget | None = None,
) -> QPushButton:
    btn = QPushButton(text, parent)
    btn.setObjectName(
        {
            "primary": "PrimaryBtn",
            "secondary": "SecondaryBtn",
            "ghost": "GhostBtn",
            "danger": "DangerBtn",
            "danger_ghost": "DangerGhost",
            "link": "LinkBtn",
            "top_save": "TopSaveBtn",
            "top_open": "TopOpenBtn",
            "preset": "PresetBtn",
            "segment": "SegmentBtn",
            "action": "ActionTile",
        }.get(kind, "SecondaryBtn")
    )
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    if icon_name:
        if icon_color is None:
            icon_color = {
                "primary": theme.ACCENT_TEXT,
                "top_open": theme.ACCENT_TEXT,
                "top_save": theme.ACCENT_INK,
                "danger": theme.ERROR,
                "danger_ghost": theme.ERROR,
                "link": theme.ACCENT_INK,
            }.get(kind, theme.TEXT_SOFT)
        btn.setIcon(icon(icon_name, icon_color, icon_size))
        btn.setIconSize(QSize(icon_size, icon_size))
    if tooltip:
        btn.setToolTip(tooltip)
    return btn


class Badge(QLabel):
    def __init__(self, text: str = "", fmt: str = "neutral", parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self.setObjectName("Badge")
        self.setProperty("fmt", fmt)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)

    def set_fmt(self, fmt: str) -> None:
        self.setProperty("fmt", fmt)
        repolish(self)


class Card(QFrame):
    def __init__(self, parent: QWidget | None = None, *, flat: bool = False) -> None:
        super().__init__(parent)
        self.setObjectName("CardFlat" if flat else "Card")


class VBox(QWidget):
    """Прозрачный контейнер с QVBoxLayout для чистого кода."""

    def __init__(self, parent: QWidget | None = None, margins: tuple[int, int, int, int] = (0, 0, 0, 0), spacing: int = 0) -> None:
        super().__init__(parent)
        self.layout = QVBoxLayout(self)
        self.layout.setContentsMargins(*margins)
        self.layout.setSpacing(spacing)


class HBox(QWidget):
    def __init__(self, parent: QWidget | None = None, margins: tuple[int, int, int, int] = (0, 0, 0, 0), spacing: int = 0) -> None:
        super().__init__(parent)
        self.layout = QHBoxLayout(self)
        self.layout.setContentsMargins(*margins)
        self.layout.setSpacing(spacing)


class ToggleSwitch(QAbstractButton):
    """Аккуратный переключатель-пилюля."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(46, 26)
        self._offset = 0.0
        self._animation = QPropertyAnimation(self, b"offset", self)
        self._animation.setDuration(130)
        self._animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.toggled.connect(self._animate)

    def _get_offset(self) -> float:
        return self._offset

    def _set_offset(self, value: float) -> None:
        self._offset = float(value)
        self.update()

    offset = Property(float, _get_offset, _set_offset)

    def _animate(self, checked: bool) -> None:
        self._animation.stop()
        self._animation.setStartValue(self._offset)
        self._animation.setEndValue(1.0 if checked else 0.0)
        self._animation.start()

    def sizeHint(self) -> QSize:
        return QSize(46, 26)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(1, 2, self.width() - 2, self.height() - 4)
        if not self.isEnabled():
            track = QColor(theme.SWITCH_DISABLED)
            knob = QColor(theme.SWITCH_KNOB_DISABLED)
        elif self.isChecked():
            track = QColor(theme.ACCENT)
            knob = QColor(theme.SWITCH_KNOB_ON)
        else:
            track = QColor(theme.SWITCH_OFF)
            knob = QColor(theme.SWITCH_KNOB_OFF)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(track)
        p.drawRoundedRect(rect, rect.height() / 2, rect.height() / 2)
        d = rect.height() - 6
        x = rect.left() + 3 + self._offset * (rect.width() - 6 - d)
        p.setBrush(knob)
        p.drawEllipse(QRectF(x, rect.top() + 3, d, d))
        p.end()


class MetricCard(QFrame):
    def __init__(self, title: str, value: str = "—", sub: str = "", accent: str | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("MetricCard")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(15, 12, 15, 12)
        lay.setSpacing(3)
        self.title_label = label(title.upper(), "MetricLabel")
        self.value_label = label(value, "MetricValue")
        self.sub_label = label(sub, "MetricSub")
        if accent:
            self.value_label.setStyleSheet(f"color: {accent};")
        lay.addWidget(self.title_label)
        lay.addWidget(self.value_label)
        lay.addWidget(self.sub_label)

    def set(self, value: str, sub: str = "") -> None:
        self.value_label.setText(value)
        self.sub_label.setText(sub)


class SlotCard(QFrame):
    clicked = Signal(object)

    def __init__(self, slot, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.slot = slot
        self.profile: Profile | None = None
        self.status = "empty"
        self.setObjectName("SlotCard")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(70)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        outer = QHBoxLayout(self)
        outer.setContentsMargins(10, 8, 9, 8)
        outer.setSpacing(10)
        self.accent = QFrame()
        self.accent.setFixedWidth(3)
        self.accent.setStyleSheet(f"background: {theme.fmt_color(slot.fmt)}; border-radius: 1px;")
        outer.addWidget(self.accent)
        body = QVBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(2)
        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        self.type_label = label(slot.label.upper(), "SlotType")
        self.type_label.setStyleSheet(f"color: {theme.fmt_color(slot.fmt)}; font-size: 10px; font-weight: 700; letter-spacing: 0.6px;")
        self.state_badge = Badge("", "success")
        self.state_badge.setStyleSheet("padding: 1px 6px; font-size: 9px;")
        top.addWidget(self.type_label)
        top.addStretch(1)
        top.addWidget(self.state_badge)
        body.addLayout(top)
        self.title_label = label("Свободный слот", "SlotName")
        self.title_label.setTextFormat(Qt.TextFormat.PlainText)
        self.title_label.setMinimumWidth(80)
        self.meta_label = label("", "SlotMeta")
        body.addWidget(self.title_label)
        body.addWidget(self.meta_label)
        outer.addLayout(body, 1)
        self.chevron = QLabel()
        self.chevron.setPixmap(icon("chevron-right", theme.MUTED, 16).pixmap(16, 16))
        self.chevron.setFixedWidth(18)
        outer.addWidget(self.chevron, 0, Qt.AlignmentFlag.AlignVCenter)

    def update_from(self, profile: Profile | None, status: str, selected: bool, part_number: str = "") -> None:
        self.profile, self.status = profile, status
        if status == "occupied" and profile is not None:
            name_obj = "SlotCardSelected" if selected else ("SlotCardDisabled" if not profile.enabled else "SlotCard")
            self.title_label.setObjectName("SlotName")
            title = profile.name if profile.name else profile.label
            if self.slot.fmt == "xmp" and self.slot.index >= 4:
                title = profile.name or f"{profile.label} · пользовательский"
            self.title_label.setText(title)
            metric = f"{profile.data_rate} MT/s  ·  CL {profile.cl_ticks}"
            if profile.vdd_mv:
                metric += f"  ·  {profile.vdd_mv / 1000:.2f} В"
            self.meta_label.setText(metric)
            self.state_badge.setText("ВКЛ" if profile.enabled else "ВЫКЛ")
            self.state_badge.set_fmt("success" if profile.enabled else "warning")
            self.state_badge.setVisible(True)
            self.accent.setStyleSheet(f"background: {theme.fmt_color(profile.fmt)}; border-radius: 1px;")
            self.chevron.setPixmap(icon("chevron-right", theme.ACCENT if selected else theme.MUTED, 16).pixmap(16, 16))
            tip = f"{slot_title(profile.slot)} · {title}\n{metric}"
            if not profile.enabled:
                tip += "\nПрофиль выключен в заголовке SPD."
        elif status == "blocked":
            name_obj = "SlotCardBlocked"
            self.title_label.setObjectName("SlotNameMuted")
            self.title_label.setText("Недоступен")
            self.meta_label.setText("Пересекается с блоком EXPO")
            self.state_badge.setVisible(False)
            self.accent.setStyleSheet(f"background: {theme.FAINT}; border-radius: 1px;")
            self.chevron.setPixmap(icon("lock", theme.FAINT, 15).pixmap(15, 15))
            tip = "Слот XMP 3/4 использует ту же область SPD, что и EXPO. Удалите или перенесите EXPO, чтобы освободить слот."
        else:
            name_obj = "SlotCardSelected" if selected else "SlotCard"
            self.title_label.setObjectName("SlotNameMuted")
            self.title_label.setText("Свободный слот")
            self.meta_label.setText("Нажмите, чтобы добавить профиль")
            self.state_badge.setVisible(False)
            self.accent.setStyleSheet(f"background: {theme.BORDER_HOVER}; border-radius: 1px;")
            self.chevron.setPixmap(icon("plus", theme.MUTED, 15).pixmap(15, 15))
            tip = f"{self.slot.label}: пустой слот. Нажмите, чтобы создать профиль или вставить из другого слота."
        self.setObjectName(name_obj)
        self.setToolTip(tip)
        repolish(self)
        repolish(self.title_label)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.slot)
            event.accept()
            return
        super().mousePressEvent(event)


def slot_title(slot) -> str:
    return slot.label


class TimingRowWidget(QFrame):
    value_edited = Signal(str, int)

    def __init__(self, key: str, parent: QWidget | None = None, *, spec=None) -> None:
        super().__init__(parent)
        self.key = key
        self.spec = spec if spec is not None else TIMING_BY_KEY[key]
        self.setMinimumHeight(35)
        self.setMaximumHeight(37)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 2, 8, 2)
        lay.setSpacing(6)
        self.name_label = label(self.spec.label, "MonoValue")
        self.name_label.setToolTip(self.spec.hint)
        self.name_label.setMinimumWidth(104)
        self.name_label.setMaximumWidth(120)
        self.spin = QSpinBox()
        self.spin.setRange(0, 0xFFFF)
        self.spin.setSingleStep(1)
        self.spin.setKeyboardTracking(False)
        self.spin.setFixedWidth(108)
        self.spin.setFixedHeight(29)
        self.spin.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.spin.setSpecialValueText("—")
        self.spin.setToolTip(f"{self.spec.hint}\nСырое значение из SPD в {self.spec.unit}.")
        self.spin.valueChanged.connect(self._changed)
        self.unit_label = label(self.spec.unit, "Faint")
        self.unit_label.setFixedWidth(24)
        self.ticks_label = label("—", "MonoMuted")
        self.ticks_label.setFixedWidth(68)
        self.ticks_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.ns_label = label("—", "MonoMuted")
        self.ns_label.setFixedWidth(78)
        self.ns_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        lay.addWidget(self.name_label)
        lay.addWidget(self.spin)
        lay.addWidget(self.unit_label)
        lay.addStretch(1)
        lay.addWidget(self.ticks_label)
        lay.addWidget(self.ns_label)

    def _changed(self, value: int) -> None:
        self.value_edited.emit(self.key, int(value))

    def set_value(self, value: int) -> None:
        self.spin.blockSignals(True)
        self.spin.setValue(int(value))
        self.spin.blockSignals(False)

    def set_timing_display(self, value: int, tck_ps: int) -> None:
        from ..core.units import time_to_ticks

        self.set_value(value)
        time_ps = int(value) * self.spec.scale
        ticks = time_to_ticks(time_ps, tck_ps) if tck_ps else 0
        self.ticks_label.setText(f"{ticks} tCK" if value else "—")
        self.ns_label.setText(f"{time_ps / 1000.0:.2f} нс" if value else "—")
        is_primary = getattr(self.spec, "primary", False) or getattr(self.spec, "group", "") == "primary"
        self.spin.setStyleSheet(f"border-color: {theme.ACCENT_BORDER};" if is_primary and value else "")


def apply_shadow(widget: QWidget, blur: int = 28, y_offset: int = 8, alpha: int = 80) -> None:
    effect = QGraphicsDropShadowEffect(widget)
    effect.setBlurRadius(blur)
    effect.setOffset(0, y_offset)
    effect.setColor(QColor(0, 0, 0, alpha))
    widget.setGraphicsEffect(effect)


def icon_label(name: str, color: str = theme.MUTED, size: int = 18) -> QLabel:
    lbl = QLabel()
    lbl.setPixmap(icon(name, color, size).pixmap(size, size))
    lbl.setFixedSize(size + 2, size + 2)
    lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
    return lbl


def divider(parent: QWidget | None = None) -> QFrame:
    line = QFrame(parent)
    line.setObjectName("SectionLine")
    line.setFixedHeight(1)
    return line
