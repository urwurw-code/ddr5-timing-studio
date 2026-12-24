"""Страницы основного рабочего пространства."""
from __future__ import annotations

import os
import re
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Callable

from PySide6.QtCore import QRegularExpression, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QPixmap, QRegularExpressionValidator
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLayout,
    QLineEdit,
    QPushButton,
    QPlainTextEdit,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..core.constants import (
    ALL_SLOTS,
    BASE_TIMING_SPECS,
    EXPO_SLOTS,
    MAX_SPEED,
    MIN_SPEED,
    PRIMARY_KEYS,
    SECONDARY_KEYS,
    SPEED_PRESETS,
    TIMING_BY_KEY,
    TIMING_SPECS,
    XMP_SLOTS,
    SlotId,
    nominal_rate_from_tck,
    slot_profile_offset,
    tck_from_rate,
)
from ..core.library import LibraryEntry, ProfileLibrary
from ..core.model import Issue, Profile, validate_profile
from ..core.spd import SpdFile
from .. import __version__
from ..core.timing import (
    MODE_HINTS,
    MODE_LABELS,
    MODE_PRESERVE_CYCLES,
    MODE_PRESERVE_NS,
)
from ..core.units import (
    encode_voltage_mv,
    time_to_ticks,
)
from . import theme
from .dialogs import ask_confirm
from .icons import icon
from .widgets import (
    Badge,
    Card,
    MetricCard,
    SlotCard,
    TimingRowWidget,
    ToggleSwitch,
    divider,
    icon_label,
    label,
    make_button,
    repolish,
)

if TYPE_CHECKING:
    from .main_window import MainWindow


def clear_layout(layout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        widget = item.widget()
        if widget is not None:
            # Сначала скрываем и отцепляем: deleteLater() обрабатывается лишь
            # следующим циклом событий, а старые виджеты не должны просвечивать
            # и участвовать в раскладке при немедленной перерисовке.
            widget.hide()
            widget.setParent(None)
            widget.deleteLater()
        else:
            child = item.layout()
            if child is not None:
                clear_layout(child)


def _fmt_raw_fields(profile: Profile) -> tuple[str, str]:
    parts = []
    for key in ("tAA", "tRCD", "tRP", "tRAS"):
        parts.append(str(profile.ticks_for(key)))
    return "-".join(parts), f"{profile.cl_ticks} · {profile.cl_ns:.2f} нс"


class ProfilesPage(QWidget):
    """Основная страница: слоты SPD слева, редактор выбранного профиля справа."""

    def __init__(self, host: "MainWindow") -> None:
        super().__init__(host)
        self.host = host
        self.doc: SpdFile | None = None
        self.selected_slot: SlotId | None = None
        self.profile: Profile | None = None
        self._syncing = False
        self.slot_cards: dict[str, SlotCard] = {}
        self.timing_rows: dict[str, TimingRowWidget] = {}
        self.voltage_spins: dict[str, QSpinBox] = {}
        self.preset_buttons: dict[int, QPushButton] = {}
        self.name_edit: QLineEdit | None = None
        self.enabled_toggle: ToggleSwitch | None = None
        self.mode_combo: QComboBox | None = None
        self.auto_toggle: ToggleSwitch | None = None
        self.speed_spin: QSpinBox | None = None
        self._build_static()

    # ------------------------------------------------------------ статический UI
    def _build_static(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)
        head = QHBoxLayout()
        head.setSpacing(10)
        titles = QVBoxLayout()
        titles.setSpacing(2)
        titles.addWidget(label("Профили разгона", "PageTitle"))
        titles.addWidget(
            label(
                "XMP 3.0 и AMD EXPO: редактируйте, копируйте, переносите и сохраняйте в базу.",
                "PageSubtitle",
            )
        )
        head.addLayout(titles, 1)
        self.new_btn = make_button("Новый профиль", "plus", "secondary")
        self.new_btn.setToolTip("Создать типовой XMP/EXPO профиль в свободном слоте")
        self.new_btn.clicked.connect(lambda: self.host.open_new_profile(self.doc, None))
        self.export_all_btn = make_button("Все в базу", "database", "secondary", icon_color=theme.ACCENT)
        self.export_all_btn.setToolTip("Сохранить все профили текущего SPD в локальную базу")
        self.export_all_btn.clicked.connect(lambda: self.host.export_all_profiles_to_db(self.doc))
        head.addWidget(self.new_btn)
        head.addWidget(self.export_all_btn)
        root.addLayout(head)

        body = QHBoxLayout()
        body.setSpacing(14)
        root.addLayout(body, 1)

        # ---- левая колонка: слоты
        left_card = Card()
        left_card.setFixedWidth(338)
        left_card.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
        left_layout = QVBoxLayout(left_card)
        left_layout.setContentsMargins(12, 12, 12, 10)
        left_layout.setSpacing(8)
        top = QHBoxLayout()
        top.setContentsMargins(2, 0, 2, 0)
        top.addWidget(label("Слоты SPD", "SectionTitle"))
        top.addStretch(1)
        self.slot_count_badge = Badge("0 профилей", "neutral")
        top.addWidget(self.slot_count_badge)
        left_layout.addLayout(top)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        inner = QWidget()
        self.slot_list_layout = QVBoxLayout(inner)
        self.slot_list_layout.setContentsMargins(0, 0, 4, 2)
        self.slot_list_layout.setSpacing(5)
        for fmt, slots, caption, hint in (
            ("xmp", XMP_SLOTS, "XMP 3.0", "1–3: именованные · 4–5: пользовательские"),
            ("expo", EXPO_SLOTS, "AMD EXPO", "2 профиля · имена не хранятся"),
        ):
            gh = QHBoxLayout()
            gh.setContentsMargins(2, 4 if fmt == "expo" else 0, 2, 0)
            gh.setSpacing(8)
            b = Badge(caption, fmt)
            gh.addWidget(b)
            h = label(hint, "Faint")
            gh.addWidget(h, 1)
            self.slot_list_layout.addLayout(gh)
            for slot in slots:
                card = SlotCard(slot)
                card.clicked.connect(self._on_slot_clicked)
                self.slot_cards[slot.key] = card
                self.slot_list_layout.addWidget(card)
        self.slot_list_layout.addStretch(1)
        scroll.setWidget(inner)
        left_layout.addWidget(scroll, 1)
        note = label("Слоты XMP 3 и 4 пересекаются с блоком EXPO и блокируются, пока он присутствует.", "Faint", wrap=True)
        left_layout.addWidget(note)
        body.addWidget(left_card)

        # ---- правая колонка: редактор
        self.editor_scroll = QScrollArea()
        self.editor_scroll.setWidgetResizable(True)
        self.editor_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.editor_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.editor_host = QWidget()
        self.editor_layout = QVBoxLayout(self.editor_host)
        self.editor_layout.setContentsMargins(0, 0, 8, 12)
        self.editor_layout.setSpacing(11)
        self.editor_scroll.setWidget(self.editor_host)
        body.addWidget(self.editor_scroll, 1)

    # ------------------------------------------------------- обновление снаружи
    def refresh_from_document(self, doc: SpdFile | None, preferred_slot: SlotId | None = None) -> None:
        self.doc = doc
        if doc is None:
            self.selected_slot = None
            clear_layout(self.editor_layout)
            return
        profiles = doc.profiles
        if preferred_slot is not None and doc.get_profile(preferred_slot) is not None:
            self.selected_slot = preferred_slot
        elif self.selected_slot is None or doc.get_profile(self.selected_slot) is None:
            self.selected_slot = profiles[0].slot if profiles else None
        self._sync_slot_cards()
        self._rebuild_editor()
        self.new_btn.setEnabled(doc is not None)
        self.export_all_btn.setEnabled(bool(profiles))

    def _sync_slot_cards(self) -> None:
        if self.doc is None:
            return
        for slot in ALL_SLOTS:
            card = self.slot_cards[slot.key]
            card.update_from(
                self.doc.get_profile(slot),
                self.doc.slot_status(slot),
                slot == self.selected_slot,
                self.doc.part_number,
            )
        profiles = self.doc.profiles
        enabled = sum(1 for p in profiles if p.enabled)
        self.slot_count_badge.setText(f"{len(profiles)} проф. · {enabled} вкл.")
        self.slot_count_badge.set_fmt("success" if profiles else "neutral")

    def _rebuild_editor(self) -> None:
        clear_layout(self.editor_layout)
        self.profile = None
        self.name_edit = None
        self.enabled_toggle = None
        self.speed_spin = None
        self.auto_toggle = None
        self.mode_combo = None
        self.preset_buttons = {}
        self.timing_rows = {}
        self.voltage_spins = {}
        if self.doc is None or self.selected_slot is None:
            self._build_no_profile_state()
            return
        profile = self.doc.get_profile(self.selected_slot)
        if profile is None:
            self._build_no_profile_state()
            return
        self.profile = profile
        self._build_editor(profile)
        self._sync_editor(profile)

    def _build_no_profile_state(self) -> None:
        holder = QWidget()
        lay = QVBoxLayout(holder)
        lay.setContentsMargins(0, 80, 0, 0)
        lay.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
        ic = QLabel()
        ic.setPixmap(icon("layers", theme.FAINT, 54).pixmap(54, 54))
        ic.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(ic, 0, Qt.AlignmentFlag.AlignHCenter)
        title = label("В этом SPD пока нет профилей", "EmptyTitle")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title.setStyleSheet("font-size: 21px;")
        lay.addWidget(title)
        sub = label(
            "Нажмите на свободный слот слева или «Новый профиль».\n"
            "Также можно вставить профиль из другого открытого SPD или из базы.",
            "EmptySubtitle",
        )
        sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        sub.setWordWrap(True)
        lay.addWidget(sub)
        self.editor_layout.addWidget(holder)
        self.editor_layout.addStretch(1)

    # ------------------------------------------------------------ построение UI
    def _build_editor(self, profile: Profile) -> None:
        # ---------- шапка профиля
        header = Card()
        hl = QVBoxLayout(header)
        hl.setContentsMargins(17, 14, 17, 12)
        hl.setSpacing(9)
        top = QHBoxLayout()
        top.setSpacing(10)
        fb = Badge(profile.slot.format_label, profile.fmt)
        fb.setMinimumWidth(68)
        top.addWidget(fb, 0, Qt.AlignmentFlag.AlignVCenter)
        name_col = QVBoxLayout()
        name_col.setSpacing(1)
        if profile.is_named_slot:
            self.name_edit = QLineEdit(profile.name)
            self.name_edit.setObjectName("NameEdit")
            self.name_edit.setMaxLength(16)
            self.name_edit.setPlaceholderText(f"Имя профиля {profile.label}")
            self.name_edit.setToolTip("Имя XMP: до 16 латинских символов. Хранится в заголовке XMP 3.0.")
            self.name_edit.setValidator(QRegularExpressionValidator(QRegularExpression(r"[\x20-\x7E]{0,16}")))
            self.name_edit.editingFinished.connect(self._on_name_finished)
            self.name_edit.setMinimumWidth(300)
            name_col.addWidget(self.name_edit)
        else:
            title_text = (
                f"{profile.label} · пользовательский"
                if profile.slot.fmt == "xmp" and profile.slot.index >= 4
                else profile.label
            )
            name_col.addWidget(label(title_text, "DetailTitle"))
        crc_ok = profile.crc_ok
        crc_text = "CRC OK" if crc_ok else "CRC требует пересчёта"
        off = slot_profile_offset(profile.slot)
        sub = label(
            f"Слот {profile.slot.label}  ·  смещение 0x{off:03X}  ·  {crc_text}"
            + ("" if profile.is_named_slot else (" · имя в EXPO не хранится" if profile.fmt == "expo" else "")),
            "SectionHint",
        )
        name_col.addWidget(sub)
        top.addLayout(name_col, 1)
        if profile.slot.fmt == "xmp" and profile.slot.index >= 4:
            tag_col = QVBoxLayout()
            tag_col.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            tag_col.addWidget(label("ПОЛЬЗОВАТЕЛЬСКИЙ", "MetricLabel"), 0, Qt.AlignmentFlag.AlignRight)
            tag_col.addWidget(label("активен, пока содержит данные", "Faint"), 0, Qt.AlignmentFlag.AlignRight)
            top.addLayout(tag_col)
        else:
            en_col = QVBoxLayout()
            en_col.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            en_col.setSpacing(3)
            cap = label("ВКЛЮЧЁН В SPD", "MetricLabel")
            cap.setAlignment(Qt.AlignmentFlag.AlignRight)
            en_col.addWidget(cap)
            self.enabled_toggle = ToggleSwitch()
            self.enabled_toggle.setChecked(profile.enabled)
            self.enabled_toggle.setToolTip("Включить или выключить профиль, не удаляя его тайминги")
            self.enabled_toggle.toggled.connect(self._on_enabled_toggled)
            en_col.addWidget(self.enabled_toggle, 0, Qt.AlignmentFlag.AlignRight)
            top.addLayout(en_col)
        hl.addLayout(top)
        actions = QHBoxLayout()
        actions.setSpacing(6)
        copy_btn = make_button("Копировать", "copy", "secondary")
        copy_btn.setToolTip("Скопировать профиль в другой слот этого или иного открытого SPD (с конвертацией XMP ↔ EXPO)")
        copy_btn.clicked.connect(lambda: self.host.open_transfer(self.doc, profile.slot, False))
        move_btn = make_button("Перенести", "move", "secondary")
        move_btn.setToolTip("Перенести профиль и удалить его из исходного слота")
        move_btn.clicked.connect(lambda: self.host.open_transfer(self.doc, profile.slot, True))
        db_btn = make_button("В базу", "database", "secondary", icon_color=theme.ACCENT)
        db_btn.setToolTip("Сохранить этот профиль в локальную базу профилей")
        db_btn.clicked.connect(lambda: self.host.export_profile_to_db(self.doc, profile.slot))
        if profile.is_named_slot:
            rename_btn = make_button("Переименовать", "edit", "secondary")
            rename_btn.setToolTip("Изменить имя XMP-профиля (до 16 латинских символов, хранится в заголовке XMP 3.0)")
            rename_btn.clicked.connect(self._focus_name_edit)
            actions.addWidget(rename_btn)
        delete_btn = make_button("Удалить", "trash", "danger_ghost")
        delete_btn.setToolTip("Удалить профиль из SPD")
        delete_btn.clicked.connect(lambda: self.host.delete_profile(self.doc, profile.slot))
        actions.addWidget(copy_btn)
        actions.addWidget(move_btn)
        actions.addWidget(db_btn)
        actions.addStretch(1)
        actions.addWidget(delete_btn)
        hl.addLayout(actions)
        self.editor_layout.addWidget(header)

        # ---------- KPI-карточки
        metrics = QHBoxLayout()
        metrics.setSpacing(10)
        self.metric_rate = MetricCard("ЧАСТОТА ДАННЫХ", "—", "", theme.ACCENT)
        self.metric_cl = MetricCard("ЛАТЕНТНОСТЬ CL", "—", "", theme.ACCENT)
        self.metric_vdd = MetricCard("НАПРЯЖЕНИЕ VDD", "—", "", None)
        self.metric_timings = MetricCard("ОСНОВНЫЕ ТАЙМИНГИ", "—", "tAA · tRCD · tRP · tRAS", None)
        for m in (self.metric_rate, self.metric_cl, self.metric_vdd, self.metric_timings):
            metrics.addWidget(m, 1)
        self.editor_layout.addLayout(metrics)

        # ---------- две колонки: настройки и тайминги
        cols = QHBoxLayout()
        cols.setSpacing(12)
        self.editor_layout.addLayout(cols)
        left_col = QVBoxLayout()
        left_col.setSpacing(11)
        left_wrap = QWidget()
        left_wrap.setFixedWidth(308)
        left_wrap.setLayout(left_col)
        left_col.setContentsMargins(0, 0, 0, 0)
        cols.addWidget(left_wrap, 0, Qt.AlignmentFlag.AlignTop)

        left_col.addWidget(self._build_frequency_card(profile))
        left_col.addWidget(self._build_voltage_card(profile))
        left_col.addStretch(1)
        cols.addWidget(self._build_timing_card(profile), 1, Qt.AlignmentFlag.AlignTop)
        self.editor_layout.addStretch(1)

    def _focus_name_edit(self) -> None:
        if self.name_edit is not None:
            self.name_edit.setFocus(Qt.FocusReason.ShortcutFocusReason)
            self.name_edit.selectAll()

    def _build_frequency_card(self, profile: Profile) -> QFrame:
        card = Card()
        lay = QVBoxLayout(card)
        lay.setContentsMargins(15, 13, 15, 13)
        lay.setSpacing(7)
        title = QHBoxLayout()
        title.addWidget(icon_label("zap", theme.ACCENT, 15))
        title.addWidget(label("ЧАСТОТА И АВТОПЕРЕСЧЁТ", "MetricLabel"))
        title.addStretch(1)
        lay.addLayout(title)
        self.speed_spin = QSpinBox()
        self.speed_spin.setRange(MIN_SPEED, MAX_SPEED)
        self.speed_spin.setSingleStep(100)
        self.speed_spin.setSuffix(" MT/s")
        self.speed_spin.setKeyboardTracking(False)
        self.speed_spin.setValue(profile.data_rate or 4800)
        self.speed_spin.setMinimumHeight(46)
        self.speed_spin.setToolTip("Целевая частота данных профиля. Изменение автоматически пересчитывает тайминги.")
        self.speed_spin.setStyleSheet(
            'font-family: "Cascadia Mono", "Consolas"; font-size: 20px; font-weight: 700; padding: 7px 10px;'
        )
        self.speed_spin.valueChanged.connect(self._on_speed_changed)
        lay.addWidget(self.speed_spin)
        self.speed_info = label("", "SectionHint")
        lay.addWidget(self.speed_info)
        preset_row = QHBoxLayout()
        preset_row.setSpacing(4)
        for rate in (5600, 6000, 6400, 6800, 7200, 8000):
            b = QPushButton(str(rate))
            b.setObjectName("PresetBtn")
            b.setCheckable(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.setToolTip(f"Быстрый выбор DDR5-{rate}")
            b.clicked.connect(lambda checked=False, r=rate: self._choose_preset(r))
            self.preset_buttons[rate] = b
            preset_row.addWidget(b, 1)
        lay.addLayout(preset_row)
        lay.addWidget(divider())
        auto_row = QHBoxLayout()
        auto_row.setSpacing(8)
        self.auto_toggle = ToggleSwitch()
        self.auto_toggle.setChecked(True)
        self.auto_toggle.setToolTip("Автоматически пересчитывать тайминги при каждой смене частоты")
        self.auto_toggle.toggled.connect(self._on_auto_toggled)
        auto_text = QVBoxLayout()
        auto_text.setSpacing(0)
        auto_text.addWidget(label("Автопересчёт таймингов", "SectionTitle"))
        auto_text.title_label = None
        self.auto_hint = label("Включён · срабатывает при смене частоты", "Faint")
        auto_text.addWidget(self.auto_hint)
        auto_row.addWidget(self.auto_toggle)
        auto_row.addLayout(auto_text, 1)
        lay.addLayout(auto_row)
        self.mode_combo = QComboBox()
        for mode in (MODE_PRESERVE_NS, MODE_PRESERVE_CYCLES):
            self.mode_combo.addItem("Время (нс) · безопасный" if mode == MODE_PRESERVE_NS else "Такты · агрессивный", mode)
        self.mode_combo.setToolTip(MODE_HINTS[MODE_PRESERVE_NS] + "\n\n" + MODE_HINTS[MODE_PRESERVE_CYCLES])
        self.mode_combo.currentIndexChanged.connect(self._on_mode_changed)
        lay.addWidget(self.mode_combo)
        self.mode_hint = label(MODE_HINTS[MODE_PRESERVE_NS], "SectionHint", wrap=True)
        self.mode_hint.setStyleSheet(f"color: {theme.MUTED}; font-size: 11px;")
        lay.addWidget(self.mode_hint)
        self.recalc_info = label("Измените частоту — тайминги пересчитаются автоматически.", "SectionHint", wrap=True)
        self.recalc_info.setStyleSheet(f"color: {theme.ACCENT_INK}; font-size: 11px;")
        lay.addWidget(self.recalc_info)
        return card

    def _build_voltage_card(self, profile: Profile) -> QFrame:
        card = Card()
        lay = QVBoxLayout(card)
        lay.setContentsMargins(15, 13, 15, 13)
        lay.setSpacing(6)
        head = QHBoxLayout()
        head.addWidget(icon_label("sliders", theme.BLUE, 15))
        head.addWidget(label("НАПРЯЖЕНИЯ", "MetricLabel"))
        head.addStretch(1)
        lay.addLayout(head)
        fields = (
            ("vdd", "VDD", self._profile_voltage(profile, "vdd")),
            ("vddq", "VDDQ", self._profile_voltage(profile, "vddq")),
            ("vpp", "VPP", self._profile_voltage(profile, "vpp")),
        )
        if profile.fmt == "xmp":
            fields += (("vmemctrl", "VPP · MEMCTRL", profile.vmemctrl_mv),)
        for key, name, mv in fields:
            row = QHBoxLayout()
            row.setSpacing(6)
            row.addWidget(label(name, "FieldLabel"))
            row.addStretch(1)
            spin = QSpinBox()
            spin.setRange(0, 3000)
            spin.setSingleStep(50)
            spin.setSuffix(" мВ")
            spin.setKeyboardTracking(False)
            spin.setFixedWidth(128)
            spin.setFixedHeight(31)
            spin.setAlignment(Qt.AlignmentFlag.AlignRight)
            spin.setValue(max(0, min(3000, int(mv))))
            spin.setToolTip("Шаг кодирования DDR5 — 50 мВ. Значение нормализуется к ближайшему допустимому.")
            spin.valueChanged.connect(lambda value, k=key: self._on_voltage_changed(k, value))
            self.voltage_spins[key] = spin
            row.addWidget(spin)
            lay.addLayout(row)
        if profile.fmt == "xmp":
            lay.addWidget(divider())
            row = QHBoxLayout()
            row.setSpacing(6)
            row.addWidget(label("Command Rate", "FieldLabel"))
            row.addStretch(1)
            self.cr_combo = QComboBox()
            self.cr_combo.setFixedWidth(128)
            self.cr_combo.setFixedHeight(31)
            self.cr_combo.addItem("Авто (0)", 0)
            self.cr_combo.addItem("1N", 1)
            self.cr_combo.addItem("2N", 2)
            self.cr_combo.addItem("3N", 3)
            self.cr_combo.setToolTip("Command Rate хранится только в XMP-профиле.")
            self.cr_combo.currentIndexChanged.connect(self._on_cr_changed)
            row.addWidget(self.cr_combo)
            lay.addLayout(row)
        else:
            self.cr_combo = None
            lay.addWidget(divider())
            info = label("EXPO не хранит Command Rate в блоке профиля.", "Faint", wrap=True)
            lay.addWidget(info)
        hint = label("DDR5: шаг сети 50 мВ. VDD/VDDQ 1.10–1.60 В типично; VPP 1.80 В.", "Faint", wrap=True)
        lay.addWidget(hint)
        return card

    @staticmethod
    def _profile_voltage(profile: Profile, key: str) -> int:
        return {
            "vdd": profile.vdd_mv,
            "vddq": profile.vddq_mv,
            "vpp": profile.vpp_mv,
            "vmemctrl": profile.vmemctrl_mv,
        }[key]

    def _build_timing_card(self, profile: Profile) -> QFrame:
        card = Card()
        lay = QVBoxLayout(card)
        lay.setContentsMargins(14, 13, 12, 12)
        lay.setSpacing(3)
        head = QHBoxLayout()
        head.setContentsMargins(6, 0, 6, 4)
        head.addWidget(icon_label("clock", theme.ACCENT, 15))
        head.addWidget(label("ТАЙМИНГИ ПРОФИЛЯ", "MetricLabel"))
        head.addStretch(1)
        hint = label("значение в SPD  →  такты  →  время", "Faint")
        head.addWidget(hint)
        lay.addLayout(head)

        def section(text: str, note: str = "") -> None:
            row = QHBoxLayout()
            row.setContentsMargins(7, 6, 7, 2)
            row.addWidget(label(text, "SectionTitle"))
            if note:
                row.addWidget(label(note, "Faint"))
            row.addStretch(1)
            lay.addLayout(row)

        section("Основные", "определяют CL и базовую задержку")
        for key in PRIMARY_KEYS:
            row = TimingRowWidget(key)
            row.value_edited.connect(self._on_timing_edited)
            self.timing_rows[key] = row
            lay.addWidget(row)
        lay.addSpacing(6)
        section("Вторичные", "tRFC хранятся в нс, остальные — в пс")
        for key in SECONDARY_KEYS:
            row = TimingRowWidget(key)
            row.value_edited.connect(self._on_timing_edited)
            self.timing_rows[key] = row
            lay.addWidget(row)

        self.issues_box = QFrame()
        self.issues_box.setObjectName("WarnBanner")
        il = QVBoxLayout(self.issues_box)
        il.setContentsMargins(10, 8, 10, 8)
        self.issues_label = label("", "SectionHint", wrap=True)
        self.issues_label.setStyleSheet(f"color: {theme.WARNING};")
        il.addWidget(self.issues_label)
        self.issues_box.setVisible(False)
        lay.addSpacing(6)
        lay.addWidget(self.issues_box)
        return card

    # ---------------------------------------------------------- синхронизация
    def _sync_editor(
        self,
        profile: Profile,
        recalc_msg: str | None = None,
        recalc_level: str = "info",
        skip_speed: bool = False,
    ) -> None:
        if self.doc is None:
            return
        self._syncing = True
        try:
            self.profile = profile
            rate = profile.data_rate
            if self.speed_spin is not None and not skip_speed:
                self.speed_spin.blockSignals(True)
                self.speed_spin.setValue(max(MIN_SPEED, min(MAX_SPEED, rate)))
                self.speed_spin.blockSignals(False)
            if hasattr(self, "speed_info"):
                self.speed_info.setText(
                    f"DDR5-{rate}  ·  tCK {profile.tck_ps} пс  ·  {1_000_000 / profile.tck_ps:.1f} МГц I/O"
                    if profile.tck_ps
                    else "tCK не задан"
                )
            for r, b in self.preset_buttons.items():
                b.blockSignals(True)
                b.setChecked(r == rate)
                b.blockSignals(False)
            if self.auto_toggle is not None and hasattr(self, "auto_hint"):
                auto = self.auto_toggle.isChecked()
                self.auto_hint.setText(
                    "Включён · срабатывает при смене частоты" if auto else "Выключен · частота меняется без пересчёта"
                )
                self.auto_hint.setStyleSheet(f"color: {theme.SUCCESS};" if auto else f"color: {theme.WARNING};")
            mode = self.mode_combo.currentData() if self.mode_combo is not None else MODE_PRESERVE_NS
            if hasattr(self, "mode_hint"):
                self.mode_hint.setText(MODE_HINTS.get(mode, ""))
            if self.name_edit is not None:
                self.name_edit.blockSignals(True)
                if self.name_edit.text() != profile.name:
                    self.name_edit.setText(profile.name)
                self.name_edit.blockSignals(False)
            if self.enabled_toggle is not None:
                self.enabled_toggle.blockSignals(True)
                self.enabled_toggle.setChecked(profile.enabled)
                self.enabled_toggle.blockSignals(False)
            for key, row in self.timing_rows.items():
                row.set_timing_display(profile.timings.get(key, 0), profile.tck_ps)
            for key, spin in self.voltage_spins.items():
                spin.blockSignals(True)
                spin.setValue(self._profile_voltage(profile, key))
                spin.blockSignals(False)
            if self.cr_combo is not None:
                self.cr_combo.blockSignals(True)
                idx = self.cr_combo.findData(int(profile.command_rate))
                if idx < 0:
                    idx = 0
                self.cr_combo.setCurrentIndex(idx)
                self.cr_combo.blockSignals(False)
            self._sync_metrics(profile)
            self._sync_validation(profile)
            if hasattr(self, "recalc_info"):
                if recalc_msg:
                    self.recalc_info.setText(recalc_msg)
                    color = {"warning": theme.WARNING, "error": theme.ERROR, "ok": theme.SUCCESS, "info": theme.ACCENT_INK}.get(
                        recalc_level, theme.ACCENT_INK
                    )
                    self.recalc_info.setStyleSheet(f"color: {color}; font-size: 11px;")
                elif not self.recalc_info.text():
                    self.recalc_info.setText("Измените частоту — тайминги пересчитаются автоматически.")
        finally:
            self._syncing = False
        self._sync_slot_cards()

    def _sync_metrics(self, profile: Profile) -> None:
        if not hasattr(self, "metric_rate"):
            return
        self.metric_rate.set(f"{profile.data_rate}", f"MT/s  ·  tCK {profile.tck_ps} пс")
        self.metric_cl.set(f"CL {profile.cl_ticks}", f"{profile.cl_ns:.2f} нс  ·  {profile.ticks_for('tAA')} tCK tAA")
        self.metric_vdd.set(f"{profile.vdd_mv / 1000:.2f} В", f"VDDQ {profile.vddq_mv / 1000:.2f} В  ·  VPP {profile.vpp_mv / 1000:.2f} В")
        ticks, _ = _fmt_raw_fields(profile)
        self.metric_timings.set(ticks, "tAA · tRCD · tRP · tRAS в тактах")

    def _sync_validation(self, profile: Profile) -> None:
        issues = [i for i in validate_profile(profile) if i.level != "info"]
        if not issues:
            self.issues_box.setVisible(False)
            return
        errors = [i for i in issues if i.level == "error"]
        self.issues_box.setObjectName("DangerBanner" if errors else "WarnBanner")
        repolish(self.issues_box)
        self.issues_box.setVisible(True)
        self.issues_label.setStyleSheet(f"color: {theme.ERROR};" if errors else f"color: {theme.WARNING};")
        self.issues_label.setText(
            ("Ошибки: " if errors else "Предупреждения: ") + "  ·  ".join(i.message for i in issues[:4])
        )

    # ------------------------------------------------------------- обработчики
    def _on_slot_clicked(self, slot: SlotId) -> None:
        if self.doc is None:
            return
        status = self.doc.slot_status(slot)
        if status == "blocked":
            self.host.toast(
                f"{slot.label} пересекается с блоком EXPO. Удалите или перенесите EXPO, чтобы освободить слот.",
                "warning",
            )
            return
        if status == "empty":
            self.host.open_new_profile(self.doc, slot)
            return
        if slot != self.selected_slot:
            self.selected_slot = slot
            self._sync_slot_cards()
            self._rebuild_editor()
            self.editor_scroll.verticalScrollBar().setValue(0)

    def _choose_preset(self, rate: int) -> None:
        if self.speed_spin is None:
            return
        if self.speed_spin.value() == rate:
            # Повторный клик не должен снимать подсветку.
            for r, b in self.preset_buttons.items():
                b.setChecked(r == rate)
            return
        self.speed_spin.setValue(rate)

    def _on_speed_changed(self, value: int) -> None:
        if self._syncing or self.doc is None or self.selected_slot is None:
            return
        doc = self.doc
        slot = self.selected_slot
        before = doc.snapshot()
        mode = self.mode_combo.currentData() if self.mode_combo is not None else MODE_PRESERVE_NS
        auto = bool(self.auto_toggle and self.auto_toggle.isChecked())
        level = "ok"
        try:
            if auto:
                result = doc.recalc_profile(slot, int(value), mode)
                msg = result.summary
                if not result.changed:
                    level = "info"
            else:
                prof = doc.get_profile(slot)
                if prof is None:
                    return
                prof.tck_ps = tck_from_rate(int(value))
                prof.crc_ok = True
                doc.write_profile(slot, prof)
                msg = "Автопересчёт выключен: tCK изменён, сырые тайминги оставлены вручную."
                level = "warning"
        except Exception as exc:
            self.host.show_error("Не удалось изменить частоту", str(exc))
            self._rebuild_editor()
            return
        prof = doc.get_profile(slot)
        if prof is None:
            return
        if before != doc.snapshot():
            self.host.note_mutation(doc, before, f"{slot.label}: частота {prof.data_rate} MT/s" + (" · автопересчёт" if auto else ""))
        self._sync_editor(prof, recalc_msg=msg, recalc_level=level)

    def _on_mode_changed(self, _index: int) -> None:
        if self.mode_combo is None or not hasattr(self, "mode_hint"):
            return
        mode = self.mode_combo.currentData()
        self.mode_hint.setText(MODE_HINTS.get(mode, ""))

    def _on_auto_toggled(self, checked: bool) -> None:
        if not hasattr(self, "auto_hint"):
            return
        self.auto_hint.setText(
            "Включён · срабатывает при смене частоты" if checked else "Выключен · частота меняется без пересчёта"
        )
        self.auto_hint.setStyleSheet(f"color: {theme.SUCCESS};" if checked else f"color: {theme.WARNING};")
        if not checked:
            self.recalc_info.setText("Автопересчёт выключен. Меняйте тайминги вручную в таблице справа.")
            self.recalc_info.setStyleSheet(f"color: {theme.WARNING}; font-size: 11px;")
        else:
            self.recalc_info.setText("Автопересчёт включён. Следующая смена частоты пересчитает тайминги.")
            self.recalc_info.setStyleSheet(f"color: {theme.ACCENT_INK}; font-size: 11px;")

    def _after_small_edit(self, before: bytes, description: str) -> Profile | None:
        assert self.doc is not None and self.selected_slot is not None
        if before != self.doc.snapshot():
            self.host.note_mutation(self.doc, before, description)
        prof = self.doc.get_profile(self.selected_slot)
        if prof is not None:
            self._sync_editor(prof, recalc_msg=description, recalc_level="info")
        return prof

    def _on_timing_edited(self, key: str, value: int) -> None:
        if self._syncing or self.doc is None or self.selected_slot is None:
            return
        doc, slot = self.doc, self.selected_slot
        prof = doc.get_profile(slot)
        if prof is None:
            return
        before = doc.snapshot()
        prof.timings[key] = int(value)
        prof.crc_ok = True
        try:
            doc.write_profile(slot, prof)
        except Exception as exc:
            self.host.show_error("Не удалось изменить тайминг", str(exc))
            return
        self._after_small_edit(before, f"{slot.label}: {TIMING_BY_KEY[key].label} = {value} {TIMING_BY_KEY[key].unit}")

    def _on_voltage_changed(self, key: str, value: int) -> None:
        if self._syncing or self.doc is None or self.selected_slot is None:
            return
        doc, slot = self.doc, self.selected_slot
        prof = doc.get_profile(slot)
        if prof is None:
            return
        normalized = encode_voltage_mv(int(value))
        before = doc.snapshot()
        setattr(prof, f"{key}_mv", normalized)
        prof.crc_ok = True
        doc.write_profile(slot, prof)
        self._after_small_edit(before, f"{slot.label}: {key.upper()} = {normalized} мВ")

    def _on_cr_changed(self, _index: int) -> None:
        if self._syncing or self.doc is None or self.selected_slot is None or self.cr_combo is None:
            return
        doc, slot = self.doc, self.selected_slot
        prof = doc.get_profile(slot)
        if prof is None:
            return
        value = int(self.cr_combo.currentData() or 0)
        if value == prof.command_rate:
            return
        before = doc.snapshot()
        prof.command_rate = value
        prof.crc_ok = True
        doc.write_profile(slot, prof)
        self._after_small_edit(before, f"{slot.label}: Command Rate = {value}N" if value else f"{slot.label}: Command Rate = авто")

    def _on_name_finished(self) -> None:
        if self._syncing or self.doc is None or self.selected_slot is None or self.name_edit is None:
            return
        prof = self.doc.get_profile(self.selected_slot)
        if prof is None:
            return
        new_name = self.name_edit.text().strip()
        if new_name == prof.name:
            return
        before = self.doc.snapshot()
        try:
            self.doc.rename_profile(self.selected_slot, new_name)
        except Exception as exc:
            self.host.toast(str(exc), "error")
            self.name_edit.setText(prof.name)
            return
        self._after_small_edit(before, f"{self.selected_slot.label}: имя → {new_name}")

    def _on_enabled_toggled(self, checked: bool) -> None:
        if self._syncing or self.doc is None or self.selected_slot is None:
            return
        slot = self.selected_slot
        before = self.doc.snapshot()
        try:
            self.doc.set_enabled(slot, bool(checked))
        except Exception as exc:
            self.host.toast(str(exc), "error")
            self._rebuild_editor()
            return
        self._after_small_edit(before, f"{slot.label}: {'включён' if checked else 'выключен'}")


class JedecPage(QWidget):
    """JEDEC-блок: идентификация модуля, базовые тайминги, диагностика."""

    def __init__(self, host: "MainWindow") -> None:
        super().__init__(host)
        self.host = host
        self.doc: SpdFile | None = None
        self._syncing = False
        self.base_rows: dict[str, TimingRowWidget] = {}
        self.identity_values: dict[str, QLabel] = {}
        self.identity_edits: dict[str, QLineEdit] = {}
        self._build_static()

    def _build_static(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)
        head = QHBoxLayout()
        head.setSpacing(10)
        titles = QVBoxLayout()
        titles.setSpacing(2)
        titles.addWidget(label("JEDEC и структура SPD", "PageTitle"))
        titles.addWidget(
            label(
                "Заводской профиль и идентификация модуля. Базовый блок JEDEC редактируется отдельно от XMP/EXPO.",
                "PageSubtitle",
            )
        )
        head.addLayout(titles, 1)
        self.kingbank_btn = make_button("Исправить AGESA / Kingbank", "shield", "secondary")
        self.kingbank_btn.setToolTip("Проверить и исправить заниженные tRFC у 24/48-Гбит («non-binary») модулей")
        self.kingbank_btn.clicked.connect(self._on_kingbank_fix)
        self.kingbank_btn.setEnabled(False)
        head.addWidget(self.kingbank_btn, 0, Qt.AlignmentFlag.AlignBottom)
        root.addLayout(head)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget()
        self.content_layout = QVBoxLayout(content)
        self.content_layout.setContentsMargins(0, 0, 8, 16)
        self.content_layout.setSpacing(11)
        scroll.setWidget(content)
        root.addWidget(scroll, 1)

        # KPI
        metrics = QHBoxLayout()
        metrics.setSpacing(10)
        self.metric_rate = MetricCard("ЧАСТОТА JEDEC", "—", "", theme.ACCENT)
        self.metric_cl = MetricCard("CL БАЗОВЫЙ", "—", "", theme.ACCENT)
        self.metric_profiles = MetricCard("ПРОФИЛИ В ФАЙЛЕ", "—", "", None)
        self.metric_crc = MetricCard("КОНТРОЛЬНЫЕ СУММЫ", "—", "", None)
        for m in (self.metric_rate, self.metric_cl, self.metric_profiles, self.metric_crc):
            metrics.addWidget(m, 1)
        self.content_layout.addLayout(metrics)
        self.kingbank_box = QFrame()
        self.kingbank_box.setObjectName("WarnBanner")
        kbl = QHBoxLayout(self.kingbank_box)
        kbl.setContentsMargins(12, 9, 12, 9)
        kbl.setSpacing(9)
        kbl.addWidget(icon_label("warning", theme.WARNING, 16), 0, Qt.AlignmentFlag.AlignTop)
        self.kingbank_label = label("", "SectionHint", wrap=True)
        self.kingbank_label.setStyleSheet(f"color: {theme.WARNING}; font-size: 12px;")
        kbl.addWidget(self.kingbank_label, 1)
        self.kingbank_box.setVisible(False)
        self.content_layout.addWidget(self.kingbank_box)

        cols = QHBoxLayout()
        cols.setSpacing(12)
        self.content_layout.addLayout(cols, 1)
        left = QVBoxLayout()
        left.setSpacing(11)
        left_wrap = QWidget()
        left_wrap.setFixedWidth(348)
        left_wrap.setLayout(left)
        left.setContentsMargins(0, 0, 0, 0)
        cols.addWidget(left_wrap, 0, Qt.AlignmentFlag.AlignTop)

        # Идентификация
        ident = Card()
        il = QVBoxLayout(ident)
        il.setContentsMargins(16, 13, 16, 13)
        il.setSpacing(7)
        ih = QHBoxLayout()
        ih.addWidget(icon_label("chip", theme.BLUE, 15))
        ih.addWidget(label("ИДЕНТИФИКАЦИЯ МОДУЛЯ", "MetricLabel"))
        ih.addStretch(1)
        il.addLayout(ih)
        rows = (
            ("part", "Part number"),
            ("dram_id", "DRAM manufacturer ID"),
            ("spd_mfr", "SPD · module vendor ID"),
            ("serial", "Серийный номер"),
            ("date", "Дата выпуска"),
            ("form", "Форм-фактор"),
            ("density", "Плотность кристалла"),
            ("device", "Разрядность · банки"),
            ("revision", "Ревизия SPD · байт используется"),
        )
        for key, caption in rows:
            row = QHBoxLayout()
            row.setSpacing(6)
            cap = label(caption, "FieldLabel")
            cap.setFixedWidth(154)
            row.addWidget(cap)
            if key in ("part", "serial", "dram_id", "spd_mfr", "date"):
                edit = QLineEdit()
                edit.setObjectName("IdentityEdit")
                edit.setAlignment(Qt.AlignmentFlag.AlignRight)
                edit.setFixedHeight(30)
                if key == "part":
                    edit.setMaxLength(30)
                    edit.setPlaceholderText("не указан")
                    edit.setValidator(QRegularExpressionValidator(QRegularExpression(r"[\x20-\x7E]{0,30}")))
                    edit.setToolTip(
                        "Part Number модуля: до 30 печатных ASCII-символов (байты 521–550). "
                        "Нажмите Enter или перейдите в другое поле — CRC JEDEC пересчитается автоматически."
                    )
                elif key == "serial":
                    edit.setMaxLength(10)
                    edit.setPlaceholderText("00000000")
                    edit.setValidator(QRegularExpressionValidator(QRegularExpression(r"(?:0[xX])?[0-9A-Fa-f]{0,8}")))
                    edit.setToolTip(
                        "Серийный номер: 4 байта 517–520, старший байт первым (8 hex-цифр, можно с 0x). "
                        "Нажмите Enter — CRC JEDEC пересчитается автоматически."
                    )
                elif key in ("dram_id", "spd_mfr"):
                    edit.setMaxLength(6)
                    edit.setPlaceholderText("80AD")
                    edit.setValidator(QRegularExpressionValidator(QRegularExpression(r"(?:0[xX])?[0-9A-Fa-f]{0,4}")))
                    if key == "dram_id":
                        edit.setToolTip(
                            "DRAM manufacturer ID: 2 байта 552–553, 4 hex-цифры (можно с 0x). "
                            "Нажмите Enter — CRC JEDEC пересчитается автоматически."
                        )
                    else:
                        edit.setToolTip(
                            "SPD · module vendor ID (JEP106 производителя модуля): 2 байта 512–513, 4 hex-цифры. "
                            "Нажмите Enter — CRC JEDEC пересчитается автоматически."
                        )
                else:
                    edit.setObjectName("IdentityEdit")
                    edit.setMaxLength(24)
                    edit.setPlaceholderText("2024-34")
                    edit.setToolTip(
                        "Дата выпуска: год 2000–2099 и неделя 1–53, например 2024-34 (байты 515–516, BCD). "
                        "Можно ввести «2024, неделя 34». Нажмите Enter — CRC JEDEC пересчитается автоматически."
                    )
                edit.editingFinished.connect(lambda k=key: self._on_identity_edit_finished(k))
                self.identity_edits[key] = edit
                row.addWidget(edit, 1)
            else:
                value = label("—", "ValueText")
                value.setWordWrap(True)
                value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
                self.identity_values[key] = value
                row.addWidget(value, 1)
            il.addLayout(row)
        edit_note = label(
            "Part Number, серийный номер, DRAM manufacturer ID, SPD · module vendor ID и дату выпуска можно изменить в полях выше — CRC JEDEC пересчитается автоматически.",
            "Faint",
            wrap=True,
        )
        il.addWidget(edit_note)
        self.content_layout.setSpacing(11)
        left.addWidget(ident)

        # Диагностика
        diag = Card()
        dl = QVBoxLayout(diag)
        dl.setContentsMargins(16, 13, 16, 13)
        dl.setSpacing(6)
        dh = QHBoxLayout()
        dh.addWidget(icon_label("shield", theme.ACCENT, 15))
        dh.addWidget(label("ДИАГНОСТИКА ОБРАЗА", "MetricLabel"))
        dh.addStretch(1)
        self.diag_badge = Badge("—", "neutral")
        dh.addWidget(self.diag_badge)
        dl.addLayout(dh)
        self.diag_layout = QVBoxLayout()
        self.diag_layout.setSpacing(5)
        dl.addLayout(self.diag_layout)
        left.addWidget(diag)
        left.addStretch(1)

        # Правая колонка — базовые тайминги
        tc = Card()
        tl = QVBoxLayout(tc)
        tl.setContentsMargins(15, 13, 13, 13)
        tl.setSpacing(3)
        th = QHBoxLayout()
        th.setContentsMargins(5, 0, 5, 4)
        th.addWidget(icon_label("clock", theme.ACCENT, 15))
        th.addWidget(label("БАЗОВЫЕ ТАЙМИНГИ JEDEC", "MetricLabel"))
        th.addStretch(1)
        th.addWidget(label("сырое значение  →  такты  →  время", "Faint"))
        tl.addLayout(th)
        controls = QHBoxLayout()
        controls.setContentsMargins(5, 2, 5, 5)
        controls.setSpacing(8)
        controls.addWidget(label("Частота", "FieldLabel"))
        self.base_speed_spin = QSpinBox()
        self.base_speed_spin.setRange(MIN_SPEED, MAX_SPEED)
        self.base_speed_spin.setSingleStep(100)
        self.base_speed_spin.setSuffix(" MT/s")
        self.base_speed_spin.setKeyboardTracking(False)
        self.base_speed_spin.setFixedWidth(162)
        self.base_speed_spin.setFixedHeight(34)
        self.base_speed_spin.valueChanged.connect(self._on_base_speed_changed)
        controls.addWidget(self.base_speed_spin)
        controls.addSpacing(4)
        self.base_auto = ToggleSwitch()
        self.base_auto.setChecked(True)
        self.base_auto.setToolTip("Автоматически пересчитывать базовые тайминги при изменении tCK")
        self.base_auto.toggled.connect(self._on_base_control_changed)
        controls.addWidget(self.base_auto)
        controls.addWidget(label("Автопересчёт", "FieldLabel"))
        controls.addStretch(1)
        self.base_mode = QComboBox()
        self.base_mode.setFixedWidth(232)
        self.base_mode.addItem("Время (нс) · безопасный", MODE_PRESERVE_NS)
        self.base_mode.addItem("Такты · агрессивный", MODE_PRESERVE_CYCLES)
        self.base_mode.setToolTip("Режим пересчёта базовых таймингов при смене частоты JEDEC.")
        self.base_mode.currentIndexChanged.connect(self._on_base_control_changed)
        controls.addWidget(self.base_mode)
        tl.addLayout(controls)
        self.base_speed_info = label("", "SectionHint")
        self.base_speed_info.setContentsMargins(5, 0, 5, 3)
        tl.addWidget(self.base_speed_info)
        tl.addWidget(divider())
        groups = (
            ("primary", "Основные", "определяют CL и базовую задержку JEDEC"),
            ("trfc_sr", "tRFC · один ранг", "SLR — single rank"),
            ("trfc_dr", "tRFC · два ранга", "DLR — dual rank"),
            ("secondary", "Вторичные", "ps-поля; tRFC хранится в нс"),
        )
        for group, title, note in groups:
            h = QHBoxLayout()
            h.setContentsMargins(7, 7, 7, 2)
            h.addWidget(label(title, "SectionTitle"))
            h.addWidget(label(note, "Faint"))
            h.addStretch(1)
            tl.addLayout(h)
            for spec in BASE_TIMING_SPECS:
                if spec.group != group:
                    continue
                row = TimingRowWidget(spec.key, spec=spec)
                row.value_edited.connect(self._on_base_timing_edited)
                self.base_rows[spec.key] = row
                tl.addWidget(row)
        cols.addWidget(tc, 1, Qt.AlignmentFlag.AlignTop)
        self.content_layout.addStretch(1)

    def refresh_from_document(self, doc: SpdFile | None) -> None:
        self.doc = doc
        if doc is None:
            return
        self._sync_all()

    def _sync_all(self, message: str | None = None) -> None:
        if self.doc is None:
            return
        d = self.doc
        self._syncing = True
        try:
            tck = d.base_tck_ps
            rate = d.base_rate
            self.metric_rate.set(str(rate) if rate else "—", f"MT/s  ·  tCK {tck} пс" if tck else "tCK не задан")
            taa = d.base_timings().get("tAA", 0)
            cl = time_to_ticks(taa, tck) if tck else 0
            self.metric_cl.set(f"CL {cl}" if cl else "—", f"{taa / 1000:.2f} нс tAA  ·  {cl * tck / 1000:.2f} нс" if cl else "tAA не задан")
            xmp_count = sum(1 for p in d.profiles if p.fmt == "xmp")
            expo_count = sum(1 for p in d.profiles if p.fmt == "expo")
            self.metric_profiles.set(f"{xmp_count} / {expo_count}", "XMP / EXPO обнаружено")
            states = [d.base_crc_ok]
            if d.xmp_header_present:
                states.append(d.xmp_header_crc_ok)
            if d.expo_present:
                states.append(d.expo_crc_ok)
            all_ok = all(states)
            self.metric_crc.set("OK" if all_ok else "Есть ошибки", "JEDEC · XMP · EXPO" if d.xmp_header_present and d.expo_present else "JEDEC" + (" · XMP" if d.xmp_header_present else "") + (" · EXPO" if d.expo_present else ""))
            self.metric_crc.value_label.setStyleSheet(f"color: {theme.SUCCESS if all_ok else theme.ERROR};")
            kb = d.analyze_kingbank_agesa()
            self._kingbank_analysis = kb
            self.kingbank_btn.setEnabled(kb.affected)
            if kb.affected:
                self.kingbank_label.setText(
                    f"Kingbank / AGESA: {kb.summary()} "
                    "Кнопка «Исправить AGESA / Kingbank» поднимет tRFC1/2/sb до 410/220/190 нс в JEDEC и во всех XMP/EXPO-профилях; CRC будут пересчитаны."
                )
                self.kingbank_box.setVisible(True)
                self.kingbank_btn.setToolTip(
                    "Исправить заниженные tRFC: 295/160/130 → 410/220/190 нс. Остальные тайминги не меняются."
                )
                self.kingbank_btn.setStyleSheet(
                    f"QPushButton#SecondaryBtn {{ color: {theme.ERROR}; border-color: {theme.WARNING_BORDER}; "
                    f"background: {theme.WARNING_BG}; }}"
                )
            else:
                self.kingbank_box.setVisible(False)
                self.kingbank_btn.setStyleSheet("")
                self.kingbank_btn.setToolTip(kb.summary())
            vals = self.identity_values
            vals["form"].setText(d.module_type)
            vals["density"].setText(f"{d.density_gb} Гбит/чип" if d.density_gb else "не указана")
            vals["device"].setText(f"x{d.device_width} · {d.bank_groups} BG ×{d.banks_per_group}")
            vals["revision"].setText(f"{d.spd_revision} · 0x{d.bytes_used:02X} ({d.bytes_used})")
            y, w = d.manufacture_year, d.manufacture_week
            editable_values = {
                "part": d.part_number,
                "serial": d.serial_number,
                "dram_id": d.dram_manufacturer_id,
                "spd_mfr": d.module_manufacturer_id,
                "date": f"{y:04d}-{w:02d}" if y is not None and w is not None else "",
            }
            for key, value in editable_values.items():
                edit = self.identity_edits.get(key)
                if edit is None:
                    continue
                edit.blockSignals(True)
                if edit.text() != value:
                    edit.setText(value)
                    edit.setCursorPosition(0)
                edit.blockSignals(False)
            self.base_speed_spin.blockSignals(True)
            self.base_speed_spin.setValue(max(MIN_SPEED, min(MAX_SPEED, rate or 4800)))
            self.base_speed_spin.blockSignals(False)
            self.base_auto.blockSignals(True)
            self.base_auto.setChecked(self.base_auto.isChecked())
            self.base_auto.blockSignals(False)
            tck_mhz = 1_000_000 / tck if tck else 0
            self.base_speed_info.setText(
                f"DDR5-{rate}  ·  tCK {tck} пс  ·  {tck_mhz:.1f} МГц I/O  ·  CL {cl}"
                + (
                    "  ·  автопересчёт включён"
                    if self.base_auto.isChecked()
                    else "  ·  автопересчёт выключен"
                )
            )
            for key, row in self.base_rows.items():
                row.set_timing_display(d.base_timings().get(key, 0), tck)
            self._refresh_diagnostics()
        finally:
            self._syncing = False
        if message:
            self.base_speed_info.setText(message)

    def _refresh_diagnostics(self) -> None:
        if self.doc is None:
            return
        clear_layout(self.diag_layout)
        issues = self.doc.validate()
        errors = sum(1 for i in issues if i.level == "error")
        warnings = sum(1 for i in issues if i.level == "warning")
        if errors:
            self.diag_badge.setText(f"{errors} ошибок")
            self.diag_badge.set_fmt("error")
        elif warnings:
            self.diag_badge.setText(f"{warnings} предупр.")
            self.diag_badge.set_fmt("warning")
        else:
            self.diag_badge.setText("Замечаний нет")
            self.diag_badge.set_fmt("success")
        if not issues:
            row = QHBoxLayout()
            row.addWidget(icon_label("check", theme.SUCCESS, 15))
            row.addWidget(label("Структура и контрольные суммы корректны.", "SectionHint", wrap=True), 1)
            self.diag_layout.addLayout(row)
            return
        for issue in issues[:8]:
            row = QHBoxLayout()
            row.setSpacing(6)
            color = {"error": theme.ERROR, "warning": theme.WARNING, "info": theme.INFO}.get(issue.level, theme.MUTED)
            row.addWidget(icon_label("warning" if issue.level != "info" else "info", color, 14), 0, Qt.AlignmentFlag.AlignTop)
            txt = f"[{issue.scope or 'SPD'}] {issue.message}"
            lbl = label(txt, "SectionHint", wrap=True)
            lbl.setStyleSheet(f"color: {color}; font-size: 11px;")
            row.addWidget(lbl, 1)
            self.diag_layout.addLayout(row)
        if len(issues) > 8:
            self.diag_layout.addWidget(label(f"…и ещё {len(issues) - 8} замечаний", "Faint"))

    def _on_identity_edit_finished(self, key: str) -> None:
        if self._syncing or self.doc is None:
            return
        edit = self.identity_edits.get(key)
        if edit is None:
            return
        d = self.doc
        before = d.snapshot()
        text = edit.text().strip()
        try:
            if key == "serial":
                if text.upper() == d.serial_number:
                    return
                canonical = d.set_serial_number(text)
                description = f"JEDEC: серийный номер → {canonical}"
            elif key == "part":
                if text == d.part_number:
                    return
                canonical = d.set_part_number(text)
                description = f"JEDEC: Part Number → {canonical or 'пусто'}"
            elif key == "dram_id":
                if text.upper().removeprefix("0X") == d.dram_manufacturer_id:
                    return
                canonical = d.set_dram_manufacturer_id(text)
                description = f"JEDEC: DRAM manufacturer ID → {canonical}"
            elif key == "spd_mfr":
                if text.upper().removeprefix("0X") == d.module_manufacturer_id:
                    return
                canonical = d.set_module_manufacturer_id(text)
                description = f"JEDEC: SPD · module vendor ID → {canonical}"
            elif key == "date":
                m = re.fullmatch(
                    r"\s*(\d{4})\s*(?:[-,./]|\s)\s*(?:(?:неделя|нед\.?|w|W|н)\s*)?(\d{1,2})\s*",
                    text,
                )
                if not m:
                    raise ValueError("Дата выпуска: введите ГГГГ-НН, например 2024-34 (или «2024, неделя 34»).")
                year_i, week_i = int(m.group(1)), int(m.group(2))
                if year_i == d.manufacture_year and week_i == d.manufacture_week:
                    return
                canonical = d.set_manufacture_date(year_i, week_i)
                description = f"JEDEC: дата выпуска → {canonical}"
            else:
                return
        except ValueError as exc:
            # Некорректный ввод не меняет SPD: возвращаем поле к значению из образа.
            self._sync_all()
            self.host.toast(str(exc), "error", 4800)
            return
        self._after_base_edit(before, description)

    def _on_kingbank_fix(self) -> None:
        if self.doc is None:
            return
        d = self.doc
        analysis = d.analyze_kingbank_agesa()
        if not analysis.affected:
            self.host.toast(analysis.summary(), "info", 4200)
            return
        changes = analysis.changes
        detail_lines = [f"{ch.scope}: {ch.field}  {ch.old_ns} → {ch.new_ns} нс" for ch in changes[:14]]
        if len(changes) > 14:
            detail_lines.append(f"…и ещё {len(changes) - 14} значений")
        detail = (
            "Будут изменены только заниженные tRFC:\n"
            + "\n".join(detail_lines)
            + "\n\nОстальные тайминги, напряжения, имена и флаги сохраняются. "
            "CRC JEDEC, XMP и EXPO пересчитаются. Действие можно отменить через Ctrl+Z до сохранения файла."
        )
        message = (
            f"Обнаружен «non-binary» модуль ({analysis.density_gb} Гбит). "
            "Kingbank записал tRFC для 16-Гбит чипов (295/160/130 нс) вместо значений для 24/48-Гбит (410/220/190 нс). "
            "В новых AGESA с Mixed Refresh Mode это может приводить к чёрному экрану / остановке на DRAM LED."
        )
        if not ask_confirm(
            self.host,
            "Исправить совместимость Kingbank с AGESA?",
            message,
            detail=detail,
            confirm_text="Исправить tRFC",
            icon_name="shield",
        ):
            return
        before = d.snapshot()
        try:
            result = d.fix_kingbank_agesa()
        except Exception as exc:
            d.restore(before)
            self.host.show_error("Не удалось исправить tRFC", str(exc))
            self.host.refresh_all()
            return
        self.host.note_mutation(d, before, result.message)
        self.host.refresh_all(self.host.profiles_page.selected_slot)
        self.host.toast(result.message + " Не забудьте сохранить SPD.", "success", 5200)

    def _after_base_edit(self, before: bytes, description: str, message: str | None = None) -> None:
        if self.doc is None:
            return
        if before != self.doc.snapshot():
            self.host.note_mutation(self.doc, before, description)
        self._sync_all(message)

    def _on_base_speed_changed(self, value: int) -> None:
        if self._syncing or self.doc is None:
            return
        auto = self.base_auto.isChecked()
        mode = self.base_mode.currentData()
        before = self.doc.snapshot()
        old_rate = self.doc.base_rate
        try:
            tck = self.doc.set_base_rate(int(value), recalc=auto, mode=mode)
        except Exception as exc:
            self.host.show_error("Не удалось изменить базовую частоту", str(exc))
            self._sync_all()
            return
        msg = (
            f"JEDEC: {old_rate} → {value} MT/s · tCK {tck} пс · тайминги пересчитаны ({'время' if mode == MODE_PRESERVE_NS else 'такты'})."
            if auto
            else f"JEDEC: {old_rate} → {value} MT/s · tCK {tck} пс · автопересчёт выключен, тайминги не изменены."
        )
        self._after_base_edit(before, f"JEDEC: частота {value} MT/s", msg)

    def _on_base_timing_edited(self, key: str, value: int) -> None:
        if self._syncing or self.doc is None:
            return
        before = self.doc.snapshot()
        try:
            self.doc.set_base_timing(key, int(value))
        except Exception as exc:
            self.host.show_error("Не удалось изменить JEDEC-тайминг", str(exc))
            self._sync_all()
            return
        spec = next(s for s in BASE_TIMING_SPECS if s.key == key)
        self._after_base_edit(before, f"JEDEC: {spec.label} = {value} {spec.unit}")

    def _on_base_control_changed(self, *_args) -> None:
        if self._syncing or self.doc is None:
            return
        self._sync_all()


class LibraryPage(QWidget):
    """Страница локальной базы профилей XMP/EXPO."""

    def __init__(self, host: "MainWindow", library: ProfileLibrary) -> None:
        super().__init__(host)
        self.host = host
        self.library = library
        self.entries: list[LibraryEntry] = []
        self.selected_id: int | None = None
        self.filter_fmt: str | None = None
        self._row_ids: list[int] = []
        self._build_static()

    def _build_static(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(12)
        head = QHBoxLayout()
        head.setSpacing(9)
        titles = QVBoxLayout()
        titles.setSpacing(2)
        titles.addWidget(label("База профилей", "PageTitle"))
        titles.addWidget(
            label(
                "Локальная библиотека XMP 3.0 и AMD EXPO. Сохранённый профиль можно вставить в любой открытый SPD.",
                "PageSubtitle",
            )
        )
        head.addLayout(titles, 1)
        self.import_btn = make_button("Импорт JSON", "download", "secondary")
        self.import_btn.setToolTip("Импортировать профили из JSON, созданного этим приложением")
        self.import_btn.clicked.connect(self._import_json)
        self.export_btn = make_button("Экспорт JSON", "export", "secondary")
        self.export_btn.setToolTip("Выгрузить всю базу в читаемый JSON-файл")
        self.export_btn.clicked.connect(self._export_json)
        head.addWidget(self.import_btn)
        head.addWidget(self.export_btn)
        root.addLayout(head)

        stats = QHBoxLayout()
        stats.setSpacing(10)
        self.stat_total = MetricCard("ВСЕГО ПРОФИЛЕЙ", "0", "локальная база SQLite", theme.ACCENT)
        self.stat_xmp = MetricCard("XMP 3.0", "0", "профилей Intel", theme.XMP)
        self.stat_expo = MetricCard("AMD EXPO", "0", "профилей AMD", theme.EXPO)
        self.stat_max = MetricCard("МАКС. ЧАСТОТА", "—", "MT/s · самый быстрый профиль", None)
        for m in (self.stat_total, self.stat_xmp, self.stat_expo, self.stat_max):
            stats.addWidget(m, 1)
        root.addLayout(stats)

        filters = QHBoxLayout()
        filters.setSpacing(6)
        self.search_edit = QLineEdit()
        self.search_edit.setObjectName("SearchEdit")
        self.search_edit.setPlaceholderText("Поиск: название, частота, CL, модуль, источник…")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setFixedWidth(390)
        self.search_edit.setMinimumHeight(36)
        self.search_edit.addAction(icon("search", theme.MUTED, 16), QLineEdit.ActionPosition.LeadingPosition)
        self.search_edit.textChanged.connect(self._on_filter_changed)
        filters.addWidget(self.search_edit)
        filters.addStretch(1)
        self.filter_buttons: dict[str | None, QPushButton] = {}
        for fmt, text in ((None, "Все"), ("xmp", "XMP 3.0"), ("expo", "AMD EXPO")):
            b = QPushButton(text)
            b.setObjectName("SegmentBtn")
            b.setCheckable(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            b.clicked.connect(lambda checked=False, f=fmt: self._set_filter(f))
            self.filter_buttons[fmt] = b
            filters.addWidget(b)
        self.filter_buttons[None].setChecked(True)
        self.count_label = label("", "Faint")
        filters.addSpacing(6)
        filters.addWidget(self.count_label)
        root.addLayout(filters)

        body = QHBoxLayout()
        body.setSpacing(12)
        root.addLayout(body, 1)
        table_card = Card()
        tl = QVBoxLayout(table_card)
        tl.setContentsMargins(5, 5, 5, 5)
        tl.setSpacing(0)
        from PySide6.QtWidgets import QStackedWidget

        self.table_stack = QStackedWidget()
        self.table = QTableWidget(0, 5)
        self.table.setObjectName("LibraryTable")
        self.table.setHorizontalHeaderLabels(["ПРОФИЛЬ", "ФОРМАТ", "ЧАСТОТА", "CL", "ИСТОЧНИК"])
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(52)
        self.table.horizontalHeader().setFixedHeight(36)
        self.table.setShowGrid(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.table.setMouseTracking(True)
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        hh.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        hh.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        hh.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        hh.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self.table.setColumnWidth(1, 104)
        self.table.setColumnWidth(2, 108)
        self.table.setColumnWidth(3, 70)
        self.table.itemSelectionChanged.connect(self._on_selection_changed)
        self.table_stack.addWidget(self.table)
        self.empty_host = QWidget()
        el = QVBoxLayout(self.empty_host)
        el.setAlignment(Qt.AlignmentFlag.AlignCenter)
        el.setSpacing(8)
        self.empty_icon = QLabel()
        self.empty_icon.setPixmap(icon("database", theme.FAINT, 54).pixmap(54, 54))
        self.empty_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        el.addWidget(self.empty_icon, 0, Qt.AlignmentFlag.AlignHCenter)
        self.empty_title = label("База пока пуста", "EmptyTitle")
        self.empty_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_title.setStyleSheet("font-size: 21px;")
        el.addWidget(self.empty_title)
        self.empty_sub = label(
            "Откройте SPD, выберите XMP или EXPO профиль и нажмите «В базу».\n"
            "Профили сохранятся локально и будут доступны даже без исходного файла.",
            "EmptySubtitle",
        )
        self.empty_sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_sub.setWordWrap(True)
        el.addWidget(self.empty_sub)
        self.table_stack.addWidget(self.empty_host)
        tl.addWidget(self.table_stack)
        body.addWidget(table_card, 1)

        self.detail_panel = QFrame()
        self.detail_panel.setObjectName("DetailPanel")
        self.detail_panel.setFixedWidth(362)
        self.detail_layout = QVBoxLayout(self.detail_panel)
        self.detail_layout.setContentsMargins(16, 15, 16, 15)
        self.detail_layout.setSpacing(7)
        body.addWidget(self.detail_panel)

    # --------------------------------------------------------------- обновление
    def refresh(self, select_id: int | None = None) -> None:
        all_entries = self.library.list_entries()
        counts = self.library.counts()
        self.stat_total.set(str(counts["total"]), "локальная база SQLite")
        self.stat_xmp.set(str(counts["xmp"]), "профилей XMP 3.0")
        self.stat_expo.set(str(counts["expo"]), "профилей AMD EXPO")
        if all_entries:
            fastest = max(all_entries, key=lambda e: e.data_rate)
            self.stat_max.set(str(fastest.data_rate), f"MT/s · {fastest.name[:30]}")
        else:
            self.stat_max.set("—", "MT/s · самый быстрый профиль")
        self.entries = self.library.list_entries(self.filter_fmt, self.search_edit.text())
        if select_id is not None:
            self.selected_id = select_id
        if self.selected_id is None or all(e.id != self.selected_id for e in self.entries):
            self.selected_id = self.entries[0].id if self.entries else None
        self.count_label.setText(f"Показано {len(self.entries)} из {counts['total']}")
        self._fill_table()
        entry = next((e for e in self.entries if e.id == self.selected_id), None)
        self._fill_detail(entry)
        self.export_btn.setEnabled(bool(all_entries))
        self._update_empty_state(counts["total"])

    def _update_empty_state(self, total: int) -> None:
        if self.entries:
            self.table_stack.setCurrentWidget(self.table)
            return
        self.table_stack.setCurrentWidget(self.empty_host)
        if total == 0:
            self.empty_title.setText("База пока пуста")
            self.empty_sub.setText(
                "Откройте SPD, выберите XMP или EXPO профиль и нажмите «В базу».\n"
                "Профили сохранятся локально и будут доступны даже без исходного файла."
            )
        else:
            self.empty_title.setText("Ничего не найдено")
            self.empty_sub.setText("Измените поисковый запрос или выберите другой формат.")

    def _fill_table(self) -> None:
        self.table.blockSignals(True)
        self.table.clearContents()
        self._row_ids = []
        self.table.setRowCount(len(self.entries))
        selected_row = -1
        for row, entry in enumerate(self.entries):
            self._row_ids.append(entry.id)
            name_item = QTableWidgetItem(entry.name)
            name_item.setToolTip(f"{entry.name}\n{entry.subtitle}\nСохранён: {entry.created_at[:10]}")
            font = QFont("Segoe UI", 10)
            font.setWeight(QFont.Weight.DemiBold)
            name_item.setFont(font)
            name_item.setData(Qt.ItemDataRole.UserRole, entry.id)
            fmt_item = QTableWidgetItem(entry.format_label)
            fmt_item.setForeground(QColor(theme.fmt_color(entry.format)))
            fmt_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            fmt_item.setToolTip("Формат профиля")
            rate_item = QTableWidgetItem(f"{entry.data_rate} MT/s")
            rate_item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            cl_item = QTableWidgetItem(f"CL {entry.cl_ticks}")
            cl_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
            source_item = QTableWidgetItem(entry.source_file or "—")
            source_item.setToolTip(entry.source_file or "Источник не указан")
            for col, item in enumerate((name_item, fmt_item, rate_item, cl_item, source_item)):
                self.table.setItem(row, col, item)
            if entry.id == self.selected_id:
                selected_row = row
        self.table.blockSignals(False)
        if selected_row >= 0:
            self.table.selectRow(selected_row)
            self.table.scrollToItem(self.table.item(selected_row, 0))
        else:
            self.table.clearSelection()

    def _fill_detail(self, entry: LibraryEntry | None) -> None:
        clear_layout(self.detail_layout)
        self.notes_edit: QPlainTextEdit | None = None
        if entry is None:
            self.detail_layout.addStretch(1)
            ic = QLabel()
            ic.setPixmap(icon("database", theme.FAINT, 54).pixmap(54, 54))
            ic.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.detail_layout.addWidget(ic, 0, Qt.AlignmentFlag.AlignHCenter)
            title = label("Выберите профиль", "DetailTitle")
            title.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.detail_layout.addWidget(title)
            sub = label(
                "Здесь появятся тайминги, напряжения и кнопка добавления в открытый SPD.",
                "SectionHint",
                wrap=True,
            )
            sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.detail_layout.addWidget(sub)
            self.detail_layout.addStretch(1)
            return
        try:
            profile = entry.profile
        except Exception as exc:
            self.detail_layout.addWidget(label(f"Не удалось прочитать запись: {exc}", "SectionHint", wrap=True))
            self.detail_layout.addStretch(1)
            return
        top = QHBoxLayout()
        top.addWidget(Badge(entry.format_label, entry.format))
        top.addStretch(1)
        top.addWidget(label(f"#{entry.id} · {entry.created_at[:10]}", "Faint"))
        self.detail_layout.addLayout(top)
        title = label(entry.name, "DetailTitle", wrap=True)
        title.setTextFormat(Qt.TextFormat.PlainText)
        self.detail_layout.addWidget(title)
        sub_text = f"Слот при экспорте: {entry.source_slot or '—'}"
        if entry.part_number:
            sub_text += f"  ·  {entry.part_number}"
        self.detail_layout.addWidget(label(sub_text, "SectionHint", wrap=True))
        self.detail_layout.addWidget(divider())
        metrics = QHBoxLayout()
        metrics.setSpacing(8)
        m1 = MetricCard("ЧАСТОТА", str(entry.data_rate), f"MT/s · tCK {entry.tck_ps} пс", theme.ACCENT)
        m2 = MetricCard("ЛАТЕНТНОСТЬ", f"CL {entry.cl_ticks}", f"{entry.cl_ns:.2f} нс", theme.ACCENT)
        metrics.addWidget(m1, 1)
        metrics.addWidget(m2, 1)
        self.detail_layout.addLayout(metrics)
        self.detail_layout.addWidget(label("ОСНОВНЫЕ ТАЙМИНГИ", "MetricLabel"))
        grid = QVBoxLayout()
        grid.setSpacing(2)
        for key in PRIMARY_KEYS:
            spec = TIMING_BY_KEY[key]
            raw = profile.timings.get(key, 0)
            tick = profile.ticks_for(key)
            row = QHBoxLayout()
            row.setSpacing(6)
            nm = label(spec.label, "MonoValue")
            nm.setMinimumWidth(88)
            row.addWidget(nm)
            val = label(f"{raw} {spec.unit}", "MonoMuted")
            val.setMinimumWidth(86)
            val.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            row.addWidget(val)
            tv = label(f"{tick} tCK", "MonoMuted")
            tv.setMinimumWidth(64)
            tv.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            row.addWidget(tv)
            ns = label(f"{profile.time_ns(key):.2f} нс", "MonoValue")
            ns.setStyleSheet("font-size: 11px;")
            ns.setMinimumWidth(74)
            ns.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            row.addWidget(ns)
            grid.addLayout(row)
        self.detail_layout.addLayout(grid)
        details = f"VDD {entry.vdd_mv / 1000:.2f} В"
        if profile.fmt == "xmp":
            details += f"  ·  CR {profile.command_rate}N" if profile.command_rate else "  ·  CR авто"
            if profile.supported_cls:
                cls_text = ", ".join(str(c) for c in profile.supported_cls)
                details += "\nМаска CL: " + cls_text
        self.detail_layout.addWidget(label(details, "Faint", wrap=True))
        note_head = QHBoxLayout()
        note_head.setSpacing(6)
        note_head.addWidget(label("ЗАМЕТКА К ПРОФИЛЮ", "MetricLabel"))
        note_head.addStretch(1)
        save_note = make_button("Сохранить", "save", "ghost", icon_size=13)
        save_note.setToolTip("Сохранить примечание в локальной базе")
        save_note.clicked.connect(lambda checked=False, eid=entry.id: self._save_note(eid))
        note_head.addWidget(save_note)
        self.detail_layout.addLayout(note_head)
        self.notes_edit = QPlainTextEdit()
        self.notes_edit.setObjectName("NotesEdit")
        self.notes_edit.setPlaceholderText("Например: стабильно на 1.35 В, TM5 пройден…")
        self.notes_edit.setPlainText(entry.notes)
        self.notes_edit.setFixedHeight(58)
        self.notes_edit.setTabChangesFocus(True)
        self.notes_edit.setToolTip("Примечание хранится только в базе профилей и не записывается в SPD.")
        self.notes_edit.setStyleSheet("font-size: 12px; padding: 5px 7px;")
        self.detail_layout.addWidget(self.notes_edit)
        source_parts = []
        if entry.source_file:
            source_parts.append(f"Источник: {entry.source_file}" + (f" · {entry.source_slot}" if entry.source_slot else ""))
        if source_parts:
            self.detail_layout.addWidget(label("\n".join(source_parts), "Faint", wrap=True))
        self.detail_layout.addStretch(1)
        primary = make_button("Добавить в открытый SPD", "plus", "primary")
        primary.setEnabled(self.host.has_documents)
        if not self.host.has_documents:
            primary.setToolTip("Сначала откройте хотя бы один SPD-файл")
        else:
            primary.setToolTip("Выбрать открытый SPD и слот назначения. При необходимости профиль будет сконвертирован.")
        primary.clicked.connect(lambda: self.host.add_library_entry_to_spd(entry))
        self.detail_layout.addWidget(primary)
        bottom = QHBoxLayout()
        bottom.setSpacing(6)
        export_one = make_button("JSON", "download", "secondary")
        export_one.setToolTip("Сохранить выбранный профиль в JSON")
        export_one.clicked.connect(lambda: self._export_entry(entry))
        delete = make_button("Удалить из базы", "trash", "danger_ghost")
        delete.setToolTip("Удалить запись из локальной базы (исходный SPD не изменяется)")
        delete.clicked.connect(lambda: self._delete_entry(entry))
        bottom.addWidget(export_one)
        bottom.addStretch(1)
        bottom.addWidget(delete)
        self.detail_layout.addLayout(bottom)

    def _save_note(self, entry_id: int) -> None:
        if self.notes_edit is None:
            return
        text = self.notes_edit.toPlainText().strip()
        entry = self.library.get(entry_id)
        if entry is None:
            return
        if text == entry.notes:
            self.host.toast("Примечание не изменилось.", "info", 1800)
            return
        updated = self.library.update(entry_id, notes=text)
        if updated is None:
            self.host.show_error("Не удалось сохранить примечание", "Запись не найдена в базе.")
            return
        self.selected_id = entry_id
        self.host.library_changed(entry_id)
        self.host.toast("Примечание сохранено в базе.", "success", 2200)

    def _on_filter_changed(self, *_args) -> None:
        self.selected_id = None
        self.refresh()

    def _set_filter(self, fmt: str | None) -> None:
        for f, b in self.filter_buttons.items():
            b.setChecked(f == fmt)
        self.filter_fmt = fmt
        self.selected_id = None
        self.refresh()

    def _on_selection_changed(self) -> None:
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return
        row = rows[0].row()
        if 0 <= row < len(self._row_ids):
            self.selected_id = self._row_ids[row]
            entry = next((e for e in self.entries if e.id == self.selected_id), None)
            self._fill_detail(entry)

    def _delete_entry(self, entry: LibraryEntry) -> None:
        from .dialogs import ask_confirm

        if not ask_confirm(
            self,
            "Удалить профиль из базы?",
            f"Запись «{entry.name}» будет удалена из локальной библиотеки.",
            detail="Исходный SPD-файл и уже записанные в него профили не изменятся.",
            confirm_text="Удалить из базы",
            danger=True,
            icon_name="trash",
        ):
            return
        self.library.delete(entry.id)
        self.selected_id = None
        self.host.library_changed()
        self.refresh()
        self.host.toast("Профиль удалён из базы.", "info")

    def _export_entry(self, entry: LibraryEntry) -> None:
        import json

        default = str(Path.home() / f"profile_{entry.format}_{entry.data_rate}_cl{entry.cl_ticks}.json")
        path, _ = QFileDialog.getSaveFileName(self, "Экспорт профиля в JSON", default, "JSON (*.json)")
        if not path:
            return
        target = Path(path)
        if target.suffix.lower() != ".json":
            target = target.with_suffix(".json")
        payload = {"schema": "ddr5studio/profile/2.0", **entry.to_dict(include_profile=True)}
        try:
            target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        except OSError as exc:
            self.host.show_error("Не удалось сохранить JSON", str(exc))
            return
        self.host.toast(f"Профиль выгружен: {target.name}", "success")

    def _export_json(self) -> None:
        default = str(Path.home() / f"ddr5_profiles_{datetime.now():%Y%m%d}.json")
        path, _ = QFileDialog.getSaveFileName(self, "Экспорт базы профилей", default, "JSON (*.json)")
        if not path:
            return
        target = Path(path)
        if target.suffix.lower() != ".json":
            target = target.with_suffix(".json")
        try:
            self.library.export_json(target)
        except OSError as exc:
            self.host.show_error("Не удалось экспортировать базу", str(exc))
            return
        self.host.toast(f"База экспортирована: {target.name}", "success")

    def _import_json(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Импорт базы профилей", str(Path.home()), "JSON (*.json);;Все файлы (*)")
        if not path:
            return
        try:
            added = self.library.import_json(path)
        except Exception as exc:
            self.host.show_error("Не удалось импортировать JSON", str(exc))
            return
        self.host.library_changed()
        self.selected_id = None
        self.refresh()
        self.host.toast(f"Импорт завершён: новых профилей — {added}.", "success")


class WelcomePage(QWidget):
    open_requested = Signal()
    demo_requested = Signal()
    recent_requested = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        # Прокручиваемая область: при большом списке недавних файлов или
        # небольшой высоте окна содержимое не сжимается и не перекрывает текст.
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setObjectName("HardwareScroll")
        host = QWidget()
        host_lay = QVBoxLayout(host)
        host_lay.setContentsMargins(12, 8, 12, 12)
        host_lay.setSpacing(0)
        scroll.setWidget(host)
        outer.addWidget(scroll)
        host_lay.addStretch(1)
        card = Card()
        card.setMaximumWidth(980)
        card.setMinimumWidth(760)
        # Явная минимальная высота: QLabel с переносом текста внутри вложенных
        # layout не всегда увеличивает sizeHint карточки, из-за чего нижние
        # элементы могли наезжать на карточки преимуществ.
        card.setMinimumHeight(620)
        self._welcome_card = card
        card.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        host_lay.addWidget(card, 0, Qt.AlignmentFlag.AlignHCenter)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(40, 26, 40, 24)
        lay.setSpacing(10)
        logo = QLabel()
        pix = theme.ASSETS_DIR / "logo.png"
        if pix.exists():
            logo.setPixmap(
                QPixmap(str(pix)).scaled(
                    64, 64, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
                )
            )
        else:
            logo.setPixmap(icon("chip", theme.ACCENT, 62).pixmap(62, 62))
        logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(logo, 0, Qt.AlignmentFlag.AlignHCenter)
        small = label(f"DDR5 TIMING STUDIO  ·  ВЕРСИЯ {__version__}", "MetricLabel")
        small.setAlignment(Qt.AlignmentFlag.AlignCenter)
        small.setStyleSheet(f"color: {theme.ACCENT_INK}; font-size: 11px; letter-spacing: 1.8px;")
        lay.addWidget(small)
        title = label("Редактор SPD DDR5 без лишних сложностей", "EmptyTitle")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title.setWordWrap(True)
        title.setStyleSheet(f"font-size: 28px; font-weight: 700; color: {theme.TEXT};")
        lay.addWidget(title)
        sub = label(
            "Открывайте 1024-байтные дампы DDR5, наглядно редактируйте XMP 3.0 и AMD EXPO, "
            "переносите профили между файлами и храните лучшие настройки в локальной базе.",
            "EmptySubtitle",
            wrap=True,
        )
        sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        sub.setWordWrap(True)
        lay.addWidget(sub)
        buttons = QHBoxLayout()
        buttons.setSpacing(9)
        buttons.addStretch(1)
        open_btn = make_button("Открыть SPD", "folder", "top_open")
        open_btn.setMinimumHeight(42)
        open_btn.setMinimumWidth(168)
        open_btn.clicked.connect(self.open_requested.emit)
        demo_btn = make_button("Открыть пример", "star", "secondary")
        demo_btn.setMinimumHeight(42)
        demo_btn.setMinimumWidth(160)
        demo_btn.setToolTip("Открыть демонстрационный дамп с профилями XMP и EXPO (копия, оригинал не меняется)")
        demo_btn.clicked.connect(self.demo_requested.emit)
        buttons.addWidget(open_btn)
        buttons.addWidget(demo_btn)
        buttons.addStretch(1)
        lay.addSpacing(4)
        lay.addLayout(buttons)
        lay.addSpacing(6)
        feats = QHBoxLayout()
        feats.setSpacing(9)
        for ic_name, color, f_title, f_sub in (
            ("swap", theme.ACCENT, "XMP ↔ EXPO без ручной возни", "Копируйте, переносите и конвертируйте профили между слотами и открытыми файлами."),
            ("zap", theme.XMP, "Умный пересчёт таймингов", "Меняете частоту — CL и тайминги пересчитываются автоматически. До и после видно сразу."),
            ("database", theme.BLUE, "Своя база профилей", "Сохраняйте удачные XMP и EXPO в SQLite и вставляйте их в любой новый SPD одним действием."),
        ):
            f = QFrame()
            f.setObjectName("MetricCard")
            f.setMinimumHeight(154)
            f.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Minimum)
            fl = QVBoxLayout(f)
            fl.setContentsMargins(13, 11, 13, 11)
            fl.setSpacing(4)
            fl.addWidget(icon_label(ic_name, color, 19))
            ft = label(f_title, "SectionTitle")
            ft.setStyleSheet("font-size: 13px;")
            ft.setWordWrap(True)
            ft.setMinimumHeight(34)
            fl.addWidget(ft)
            fs = label(f_sub, "SectionHint", wrap=True)
            fs.setStyleSheet(f"font-size: 11px; color: {theme.MUTED};")
            fs.setMinimumHeight(50)
            fl.addWidget(fs, 1)
            feats.addWidget(f, 1)
        lay.addLayout(feats)
        self.recent_host = QWidget()
        self.recent_layout = QVBoxLayout(self.recent_host)
        self.recent_layout.setContentsMargins(0, 5, 0, 0)
        self.recent_layout.setSpacing(5)
        self.recent_host.setVisible(False)
        lay.addWidget(self.recent_host)
        safety = label(
            "Основной редактор работает с файлами SPD. Аппаратные операции через Arduino находятся на отдельной "
            "странице «Планка SPD (Arduino)». Перед перезаписью сохраняется резервная копия, CRC пересчитываются автоматически.",
            "Faint",
            wrap=True,
        )
        safety.setAlignment(Qt.AlignmentFlag.AlignCenter)
        safety.setMinimumHeight(32)
        lay.addWidget(safety)
        host_lay.addStretch(1)

    def set_recent(self, paths: list[str]) -> None:
        clear_layout(self.recent_layout)
        paths = [p for p in paths if p][:5]
        self.recent_host.setVisible(bool(paths))
        if not paths:
            self._welcome_card.setMinimumHeight(620)
            return
        self._welcome_card.setMinimumHeight(620 + 28 + len(paths) * 39)
        caption = label("НЕДАВНИЕ ФАЙЛЫ", "MetricLabel")
        caption.setContentsMargins(3, 0, 0, 0)
        self.recent_layout.addWidget(caption)
        for path in paths:
            p = Path(path)
            full_text = f"   {p.name}      {p.parent}"
            btn = QPushButton(full_text)
            btn.setText(btn.fontMetrics().elidedText(full_text, Qt.TextElideMode.ElideMiddle, 840))
            btn.setObjectName("SecondaryBtn")
            btn.setIcon(icon("file", theme.MUTED, 15))
            btn.setIconSize(QSize(15, 15))
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setToolTip(path)
            btn.style().unpolish(btn)
            btn.style().polish(btn)
            btn.setMinimumHeight(34)
            btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            btn.setStyleSheet("text-align: left; padding: 7px 11px; font-weight: 500;")
            btn.clicked.connect(lambda checked=False, p=path: self.recent_requested.emit(p))
            self.recent_layout.addWidget(btn)
