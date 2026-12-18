"""Темы оформления DDR5 Timing Studio: 5 светлых, 5 тёмных и пользовательские."""
from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from string import Template
from typing import Any, Iterable

from PySide6.QtGui import QColor, QPalette

ASSETS_DIR = Path(__file__).resolve().parent.parent / "assets"
ICON_DIR = ASSETS_DIR / "icons"

# Поля, которые пользователь может менять в своей теме.
CUSTOM_SEED_KEYS = (
    "bg",
    "surface",
    "text",
    "muted",
    "accent",
    "xmp",
    "expo",
    "info",
    "success",
    "warning",
    "error",
)
SEED_LABELS = {
    "bg": "Фон окна",
    "surface": "Поверхность карточек",
    "text": "Основной текст",
    "muted": "Приглушённый текст",
    "accent": "Акцент / кнопки",
    "xmp": "Цвет XMP",
    "expo": "Цвет EXPO",
    "info": "Информация",
    "success": "Успех",
    "warning": "Предупреждение",
    "error": "Ошибка",
}


@dataclass(frozen=True)
class Theme:
    id: str
    name: str
    kind: str  # "light" | "dark"
    seeds: dict[str, str] = field(default_factory=dict)
    builtin: bool = True
    description: str = ""

    @property
    def is_light(self) -> bool:
        return self.kind == "light"

    @property
    def kind_label(self) -> str:
        return "Светлая" if self.is_light else "Тёмная"


def _rgb(value: str) -> tuple[int, int, int]:
    v = value.strip().lstrip("#")
    if len(v) == 3:
        v = "".join(ch * 2 for ch in v)
    if len(v) != 6:
        raise ValueError(f"Цвет должен быть в формате #RRGGBB: {value!r}")
    return int(v[0:2], 16), int(v[2:4], 16), int(v[4:6], 16)


def _hex(r: int, g: int, b: int) -> str:
    return f"#{max(0, min(255, round(r))):02X}{max(0, min(255, round(g))):02X}{max(0, min(255, round(b))):02X}"


def normalize_hex(value: str, fallback: str = "#808080") -> str:
    try:
        return _hex(*_rgb(value))
    except Exception:
        return fallback.upper()


def mix(a: str, b: str, weight: float) -> str:
    """Смешать цвета: weight=0 → a, weight=1 → b."""
    ar, ag, ab = _rgb(a)
    br, bg, bb = _rgb(b)
    w = max(0.0, min(1.0, float(weight)))
    return _hex(ar + (br - ar) * w, ag + (bg - ag) * w, ab + (bb - ab) * w)


def relative_luminance(color: str) -> float:
    r, g, b = (c / 255.0 for c in _rgb(color))

    def lin(c: float) -> float:
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b)


def contrast_text(background: str) -> str:
    """Выбрать тёмный или белый текст по фактическому контрасту (WCAG)."""
    lum = relative_luminance(background)
    dark = "#10231F"
    contrast_white = 1.05 / (lum + 0.05)
    # Белый текст — основной вариант для насыщенных акцентов; если он даёт
    # недостаточный контраст (светлый акцент вроде сиреневого), берём тёмный.
    return "#FFFFFF" if contrast_white >= 3.0 else dark


@lru_cache(maxsize=256)
def _resolve(kind: str, seed_items: tuple[tuple[str, str], ...]) -> dict[str, str]:
    s = dict(seed_items)
    light = kind == "light"
    bg = normalize_hex(s["bg"])
    surface = normalize_hex(s["surface"])
    text = normalize_hex(s["text"])
    muted = normalize_hex(s["muted"])
    accent = normalize_hex(s["accent"])
    p: dict[str, str] = {
        "bg": bg,
        "surface": surface,
        "text": text,
        "muted": muted,
        "accent": accent,
        "kind": kind,
    }
    for key in ("xmp", "expo", "info", "success", "warning", "error"):
        p[key] = normalize_hex(s.get(key, accent))
    p["blue"] = p["info"]

    if light:
        p["bg_deep"] = mix(bg, text, 0.035)
        p["header_bg"] = mix(surface, bg, 0.30)
        p["sidebar_bg"] = mix(surface, bg, 0.42)
        p["status_bg"] = mix(bg, text, 0.025)
        p["surface_alt"] = mix(surface, bg, 0.55)
        p["border"] = mix(bg, text, 0.14)
        p["border_soft"] = mix(bg, text, 0.085)
        p["border_strong"] = mix(bg, text, 0.25)
        p["border_hover"] = mix(p["border"], accent, 0.40)
        p["surface3"] = mix(surface, p["border"], 0.45)
        p["text_soft"] = mix(text, surface, 0.14)
        p["faint"] = mix(muted, surface, 0.30)
        p["input_bg"] = surface
        p["input_focus"] = surface
        p["hover_bg"] = mix(surface, accent, 0.085)
        p["accent_soft"] = mix(surface, accent, 0.115)
        p["accent_soft_hover"] = mix(surface, accent, 0.18)
        p["accent_soft_strong"] = mix(surface, accent, 0.25)
        p["accent_border"] = mix(accent, surface, 0.35)
        p["accent_hover"] = mix(accent, "#000000", 0.09)
        p["accent_pressed"] = mix(accent, "#000000", 0.17)
        p["accent_ink"] = mix(accent, text, 0.18)
        p["disabled_bg"] = mix(surface, bg, 0.5)
        p["disabled_text"] = mix(muted, bg, 0.36)
        p["switch_off"] = mix(p["border"], text, 0.10)
        p["switch_knob_off"] = surface
        p["switch_disabled"] = mix(p["border"], bg, 0.35)
        p["switch_knob_disabled"] = mix(muted, surface, 0.55)
        p["toast_bg"] = mix(surface, accent, 0.11)
    else:
        p["bg_deep"] = mix(bg, "#000000", 0.32)
        p["header_bg"] = mix(bg, surface, 0.42)
        p["sidebar_bg"] = mix(bg, surface, 0.34)
        p["status_bg"] = mix(bg, "#000000", 0.25)
        p["surface_alt"] = mix(surface, text, 0.045)
        p["border"] = mix(surface, text, 0.14)
        p["border_soft"] = mix(surface, text, 0.08)
        p["border_strong"] = mix(surface, text, 0.27)
        p["border_hover"] = mix(p["border"], accent, 0.35)
        p["surface3"] = mix(surface, text, 0.10)
        p["text_soft"] = mix(text, surface, 0.13)
        p["faint"] = mix(muted, surface, 0.25)
        p["input_bg"] = mix(surface, bg, 0.48)
        p["input_focus"] = mix(surface, bg, 0.30)
        p["hover_bg"] = mix(surface, text, 0.065)
        p["accent_soft"] = mix(surface, accent, 0.14)
        p["accent_soft_hover"] = mix(surface, accent, 0.21)
        p["accent_soft_strong"] = mix(surface, accent, 0.27)
        p["accent_border"] = mix(accent, surface, 0.45)
        p["accent_hover"] = mix(accent, "#FFFFFF", 0.16)
        p["accent_pressed"] = mix(accent, "#000000", 0.14)
        p["accent_ink"] = accent
        p["disabled_bg"] = mix(surface, bg, 0.25)
        p["disabled_text"] = mix(muted, bg, 0.38)
        p["switch_off"] = mix(surface, text, 0.17)
        p["switch_knob_off"] = mix(text, muted, 0.35)
        p["switch_disabled"] = mix(surface, text, 0.07)
        p["switch_knob_disabled"] = mix(muted, surface, 0.5)
        p["toast_bg"] = mix(surface, accent, 0.16)

    p["accent_text"] = contrast_text(accent)
    p["switch_knob_on"] = p["accent_text"]
    p["toast_text"] = p["text"]
    p["selected_border"] = accent
    p["selected_bg"] = p["accent_soft"]
    p["table_head_bg"] = p["surface_alt"]
    p["table_row_border"] = p["border_soft"]
    p["chip_bg"] = p["surface_alt"]
    p["scroll_handle"] = p["border_strong"]
    p["scroll_handle_hover"] = mix(p["border_strong"], text, 0.25)
    p["danger_bg"] = mix(surface, p["error"], 0.12 if light else 0.18)
    p["danger_border"] = mix(surface, p["error"], 0.35 if light else 0.42)
    p["danger_text"] = p["error"]
    for role in ("xmp", "expo", "info", "success", "warning", "error"):
        p[role + "_bg"] = mix(surface, p[role], 0.10 if light else 0.18)
        p[role + "_border"] = mix(surface, p[role], 0.30 if light else 0.42)
    return p


def palette_for(theme: Theme) -> dict[str, str]:
    items = tuple(sorted((k, normalize_hex(v)) for k, v in theme.seeds.items() if k in CUSTOM_SEED_KEYS))
    return dict(_resolve(theme.kind, items))


def _seed(bg: str, surface: str, text: str, muted: str, accent: str, xmp: str, expo: str,
          info: str, success: str, warning: str, error: str) -> dict[str, str]:
    return {
        "bg": bg, "surface": surface, "text": text, "muted": muted, "accent": accent,
        "xmp": xmp, "expo": expo, "info": info, "success": success, "warning": warning, "error": error,
    }


BUILTIN_THEMES: list[Theme] = [
    # ---- 5 светлых ----
    Theme("light_day", "Дневная", "light", _seed(
        "#F3F6FA", "#FFFFFF", "#142135", "#5D708A", "#0D9488", "#B45309", "#BE3455",
        "#2563EB", "#15805A", "#A86409", "#C23A52"), description="Нейтральная светлая тема с бирюзовым акцентом"),
    Theme("light_warm", "Тёплая бумага", "light", _seed(
        "#F8F3EA", "#FFFDF8", "#2C251B", "#7A6A55", "#0F766E", "#B45309", "#B8324F",
        "#2563A6", "#2C7A52", "#9A5B0B", "#B83232"), description="Мягкий кремовый фон и тёплые чернила"),
    Theme("light_ice", "Ледяная", "light", _seed(
        "#EEF5FC", "#FBFDFF", "#10253D", "#58728E", "#0B7FAB", "#B35A12", "#C0356A",
        "#2563EB", "#0C836E", "#9A640E", "#C13A52"), description="Прохладная голубая светлая тема"),
    Theme("light_mint", "Мятная", "light", _seed(
        "#EEF8F2", "#FCFFFD", "#15332B", "#58786B", "#0B8A68", "#A65A12", "#B53A59",
        "#2273B8", "#0D7F5C", "#9A6A10", "#BC3B4D"), description="Светлая тема с зелёным подтоном"),
    Theme("light_lavender", "Лаванда", "light", _seed(
        "#F4F0FA", "#FEFCFF", "#261E3C", "#6D6388", "#6D4BC2", "#B05B15", "#C13B71",
        "#3B6EDB", "#168164", "#9F6A0C", "#BE3556"), description="Светлая лавандовая тема"),
    # ---- 5 тёмных ----
    Theme("dark_ocean", "Океан", "dark", _seed(
        "#080E18", "#101A2B", "#ECF4FF", "#8298B6", "#51E3C2", "#FFB25B", "#FF6F8D",
        "#6CB5FF", "#4ED9A0", "#F6C35B", "#FF728A"), description="Глубокий синий с бирюзовым акцентом"),
    Theme("dark_graphite", "Графит", "dark", _seed(
        "#111214", "#1B1D21", "#F0F1F4", "#9A9FA8", "#77D7C5", "#F5B65A", "#F27A8F",
        "#78A9FF", "#57D29A", "#EFC05C", "#FF6E86"), description="Нейтральный графитовый тёмный интерфейс"),
    Theme("dark_midnight", "Полночь", "dark", _seed(
        "#0D1021", "#171B35", "#ECECFF", "#9298C2", "#8B9CFF", "#FFB86B", "#FF7CA8",
        "#65B8FF", "#5BD6A5", "#F2C15D", "#FF708E"), description="Тёмно-синий с сиреневым акцентом"),
    Theme("dark_forest", "Изумруд", "dark", _seed(
        "#08130F", "#10201A", "#EAF7EF", "#85A697", "#5FE0B0", "#FFB45B", "#FF738D",
        "#6DB6FF", "#66DDA8", "#ECC05F", "#FF7288"), description="Тёмный интерфейс с лесным зелёным"),
    Theme("dark_copper", "Уголь и медь", "dark", _seed(
        "#151210", "#211C19", "#F5EDE6", "#A89B90", "#E8A26B", "#FFD07A", "#FF7D9A",
        "#7AB5FF", "#68D6A0", "#EFC15C", "#FF748C"), description="Тёплый тёмно-угольный интерфейс"),
]
BUILTIN_BY_ID = {t.id: t for t in BUILTIN_THEMES}
DEFAULT_THEME_ID = "light_day"


class ThemeManager:
    """Хранит пользовательские темы в themes.json рядом с базой профилей."""

    def __init__(self, data_dir: str | Path) -> None:
        self.data_dir = Path(data_dir)
        self.path = self.data_dir / "themes.json"
        self.custom: list[Theme] = []
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            for item in data.get("themes", []):
                tid = str(item.get("id", ""))
                if not tid.startswith("custom-") or tid in BUILTIN_BY_ID:
                    continue
                kind = item.get("kind", "light")
                if kind not in ("light", "dark"):
                    kind = "light"
                seeds = {k: normalize_hex(str(item.get("seeds", {}).get(k, "#808080"))) for k in CUSTOM_SEED_KEYS}
                name = str(item.get("name", "Моя тема")).strip()[:48] or "Моя тема"
                self.custom.append(Theme(tid, name, kind, seeds, builtin=False, description="Пользовательская тема"))
        except Exception:
            self.custom = []

    def _write(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        data = {"schema": "ddr5studio/themes/1.0", "themes": [
            {"id": t.id, "name": t.name, "kind": t.kind, "seeds": dict(t.seeds)} for t in self.custom
        ]}
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    def all(self) -> list[Theme]:
        return [*BUILTIN_THEMES, *self.custom]

    def get(self, theme_id: str | None) -> Theme | None:
        if not theme_id:
            return None
        for t in self.all():
            if t.id == theme_id:
                return t
        return None

    def default(self) -> Theme:
        return BUILTIN_BY_ID[DEFAULT_THEME_ID]

    def save_custom(self, theme: Theme) -> Theme:
        if theme.builtin or not theme.id.startswith("custom-"):
            raise ValueError("Сохранять можно только пользовательские темы.")
        name = (theme.name or "").strip()[:48]
        if not name:
            raise ValueError("У темы должно быть название.")
        seeds = {k: normalize_hex(theme.seeds.get(k, "#808080")) for k in CUSTOM_SEED_KEYS}
        clean = Theme(theme.id, name, theme.kind if theme.kind in ("light", "dark") else "light",
                      seeds, builtin=False, description="Пользовательская тема")
        replaced = False
        for i, old in enumerate(self.custom):
            if old.id == clean.id:
                self.custom[i] = clean
                replaced = True
                break
        if not replaced:
            self.custom.append(clean)
        self._write()
        return clean

    def delete_custom(self, theme_id: str) -> bool:
        new = [t for t in self.custom if t.id != theme_id]
        if len(new) == len(self.custom):
            return False
        self.custom = new
        self._write()
        return True

    @staticmethod
    def new_theme_from(theme: Theme, kind: str | None = None) -> Theme:
        kind = kind or theme.kind
        seeds = {k: theme.seeds.get(k, "#808080") for k in CUSTOM_SEED_KEYS}
        return Theme("custom-" + uuid.uuid4().hex[:10], "Моя тема", kind, seeds, builtin=False, description="Пользовательская тема")


# --- Применение темы и глобальные константы для inline-стилей -----------------
_CURRENT_PALETTE: dict[str, str] = palette_for(BUILTIN_BY_ID[DEFAULT_THEME_ID])
for _k, _v in _CURRENT_PALETTE.items():
    if _k != "kind":
        globals()[_k.upper()] = _v
# Совместимые имена, используемые виджетами.
BG_DEEP = globals().get("BG_DEEP", "#E9EEF4")
SURFACE_2 = globals().get("SURFACE_ALT", "#F7F9FC")
ACCENT_DARK = globals().get("ACCENT_PRESSED", "#0A7D72")
TOAST_BG = globals().get("TOAST_BG", "#E2F4F1")
TOAST_TEXT = globals().get("TOAST_TEXT", "#142135")


def current_palette() -> dict[str, str]:
    return dict(_CURRENT_PALETTE)


def current_kind() -> str:
    return _CURRENT_PALETTE.get("kind", "light")


def set_current(theme: Theme) -> dict[str, str]:
    """Обновить глобальные цветовые константы (их читают inline-стили)."""
    global _CURRENT_PALETTE, BG_DEEP, SURFACE_2, ACCENT_DARK, TOAST_BG, TOAST_TEXT
    p = palette_for(theme)
    _CURRENT_PALETTE = p
    for k, v in p.items():
        if k != "kind":
            globals()[k.upper()] = v
    BG_DEEP = p["bg_deep"]
    SURFACE_2 = p["surface_alt"]
    ACCENT_DARK = p["accent_pressed"]
    TOAST_BG = p["toast_bg"]
    TOAST_TEXT = p["toast_text"]
    return p


def apply_theme(app, theme: Theme) -> None:
    """Применить тему к QApplication: палитра, QSS и глобальные цветовые константы."""
    p = set_current(theme)
    app.setProperty("themeKind", theme.kind)
    app.setProperty("themeId", theme.id)
    pal = app.style().standardPalette()
    pal.setColor(QPalette.ColorRole.Window, QColor(p["bg"]))
    pal.setColor(QPalette.ColorRole.Base, QColor(p["surface"]))
    pal.setColor(QPalette.ColorRole.AlternateBase, QColor(p["surface_alt"]))
    pal.setColor(QPalette.ColorRole.WindowText, QColor(p["text"]))
    pal.setColor(QPalette.ColorRole.Text, QColor(p["text"]))
    pal.setColor(QPalette.ColorRole.Button, QColor(p["surface"]))
    pal.setColor(QPalette.ColorRole.ButtonText, QColor(p["text"]))
    pal.setColor(QPalette.ColorRole.Highlight, QColor(p["accent"]))
    pal.setColor(QPalette.ColorRole.HighlightedText, QColor(p["accent_text"]))
    pal.setColor(QPalette.ColorRole.ToolTipBase, QColor(p["surface_alt"]))
    pal.setColor(QPalette.ColorRole.ToolTipText, QColor(p["text"]))
    app.setPalette(pal)
    app.setStyleSheet(build_qss(theme))


def fmt_color(fmt: str) -> str:
    return XMP if fmt == "xmp" else EXPO


def fmt_bg(fmt: str) -> str:
    return XMP_BG if fmt == "xmp" else EXPO_BG


_QSS_TEMPLATE = Template(r"""
* { outline: 0; }
QWidget {
    color: $text;
    font-family: "Segoe UI", "Segoe UI Variable Text", sans-serif;
    font-size: 13px;
}
QMainWindow, QDialog { background: $bg; }
QToolTip {
    background: $surface_alt; color: $text; border: 1px solid $border_strong;
    border-radius: 6px; padding: 6px 8px;
}
QFrame#AppRoot { background: $bg; }
QFrame#AppHeader { background: $header_bg; border-bottom: 1px solid $border_soft; }
QFrame#Sidebar { background: $sidebar_bg; border-right: 1px solid $border_soft; }
QFrame#DocBar { background: $bg; border-bottom: 1px solid $border_soft; }
QFrame#StatusBar { background: $status_bg; border-top: 1px solid $border_soft; }
QFrame#Card { background: $surface; border: 1px solid $border; border-radius: 14px; }
QFrame#CardFlat { background: $surface_alt; border: 1px solid $border_soft; border-radius: 12px; }
QFrame#DocChip { background: $surface_alt; border: 1px solid $border; border-radius: 9px; }
QFrame#DocChipActive { background: $accent_soft; border: 1px solid $accent_border; border-radius: 9px; }
QFrame#SlotCard { background: $surface_alt; border: 1px solid $border_soft; border-radius: 11px; }
QFrame#SlotCard:hover { background: $hover_bg; border-color: $border_hover; }
QFrame#SlotCardSelected { background: $accent_soft; border: 1px solid $selected_border; }
QFrame#SlotCardSelected:hover { background: $accent_soft_hover; border-color: $accent; }
QFrame#SlotCardBlocked { background: $disabled_bg; border: 1px solid $border_soft; }
QFrame#SlotCardDisabled { background: $disabled_bg; border: 1px solid $border_soft; }
QFrame#MetricCard { background: $surface_alt; border: 1px solid $border_soft; border-radius: 11px; }
QFrame#WarnBanner { background: $warning_bg; border: 1px solid $warning_border; border-radius: 10px; }
QFrame#InfoBanner { background: $info_bg; border: 1px solid $info_border; border-radius: 10px; }
QFrame#DangerBanner { background: $danger_bg; border: 1px solid $danger_border; border-radius: 10px; }
QFrame#SuccessBanner { background: $success_bg; border: 1px solid $success_border; border-radius: 10px; }
QFrame#FieldBox { background: $input_bg; border: 1px solid $border; border-radius: 9px; }
QFrame#Toast { background: $toast_bg; border: 1px solid $accent_border; border-radius: 12px; }
QFrame#DialogCard { background: $surface; border: 1px solid $border_strong; border-radius: 16px; }
QFrame#DialogDest { background: $surface_alt; border: 1px solid $border; border-radius: 10px; }
QFrame#DialogDestSelected { background: $accent_soft; border: 1px solid $selected_border; border-radius: 10px; }
QFrame#DestRow { background: transparent; border: 1px solid $border; border-radius: 9px; }
QFrame#DestRow:hover { background: $hover_bg; border-color: $border_hover; }
QFrame#SectionLine { background: $border_soft; max-height: 1px; min-height: 1px; border: none; }
QFrame#SidebarTip { background: $surface_alt; border: 1px solid $border_soft; border-radius: 12px; }
QFrame#DetailPanel { background: $surface_alt; border: 1px solid $border; border-radius: 12px; }
QLabel#DialogIconBox {
    background: $accent_soft; border: 1px solid $accent_border; border-radius: 10px;
}

QLabel { background: transparent; }
QLabel#AppTitle { font-size: 20px; font-weight: 700; letter-spacing: 0.2px; color: $text; }
QLabel#AppSubtitle { color: $muted; font-size: 11px; letter-spacing: 0.4px; }
QLabel#PageTitle { font-size: 26px; font-weight: 700; color: $text; }
QLabel#PageSubtitle { color: $muted; font-size: 13px; }
QLabel#SectionTitle { font-size: 15px; font-weight: 650; color: $text; }
QLabel#SectionHint { color: $muted; font-size: 12px; }
QLabel#Muted { color: $muted; }
QLabel#Faint { color: $faint; font-size: 11px; }
QLabel#MetricLabel { color: $muted; font-size: 10px; font-weight: 700; letter-spacing: 1.1px; }
QLabel#MetricValue { font-family: "Cascadia Mono", "Consolas"; font-size: 25px; font-weight: 700; color: $text; }
QLabel#MetricSub { color: $muted; font-size: 12px; }
QLabel#BigCl { font-family: "Cascadia Mono", "Consolas"; font-size: 42px; font-weight: 700; color: $accent; }
QLabel#MonoValue { font-family: "Cascadia Mono", "Consolas"; font-size: 13px; color: $text; }
QLabel#MonoMuted { font-family: "Cascadia Mono", "Consolas"; font-size: 11px; color: $muted; }
QLabel#ValueText { font-family: "Cascadia Mono", "Consolas"; font-size: 15px; font-weight: 650; color: $text; }
QLabel#FieldLabel { color: $muted; font-size: 12px; }
QLabel#SlotName { font-size: 13px; font-weight: 600; color: $text; }
QLabel#SlotNameMuted { font-size: 13px; color: $muted; }
QLabel#SlotMeta { color: $muted; font-size: 11px; }
QLabel#SlotType { font-size: 10px; font-weight: 700; letter-spacing: 0.6px; }
QLabel#Badge { border-radius: 6px; padding: 3px 8px; font-size: 10px; font-weight: 700; letter-spacing: 0.4px; }
QLabel#Badge[fmt="xmp"] { background: $xmp_bg; color: $xmp; }
QLabel#Badge[fmt="expo"] { background: $expo_bg; color: $expo; }
QLabel#Badge[fmt="neutral"] { background: $chip_bg; color: $text_soft; }
QLabel#Badge[fmt="success"] { background: $success_bg; color: $success; }
QLabel#Badge[fmt="warning"] { background: $warning_bg; color: $warning; }
QLabel#Badge[fmt="error"] { background: $error_bg; color: $error; }
QLabel#Badge[fmt="info"] { background: $info_bg; color: $info; }
QLabel#EmptyTitle { font-size: 24px; font-weight: 700; color: $text; }
QLabel#EmptySubtitle { font-size: 14px; color: $muted; }
QLabel#DetailTitle { font-size: 19px; font-weight: 700; color: $text; }
QLabel#DetailSub { color: $muted; font-size: 12px; }

QPushButton {
    border: none; border-radius: 9px; padding: 8px 14px; color: $text_soft; background: transparent; font-weight: 600;
}
QPushButton:hover { background: $hover_bg; }
QPushButton:pressed { background: $accent_soft_hover; }
QPushButton:disabled { color: $disabled_text; background: transparent; }
QPushButton#PrimaryBtn { background: $accent; color: $accent_text; font-weight: 700; padding: 9px 18px; border: 1px solid $accent_hover; }
QPushButton#PrimaryBtn:hover { background: $accent_hover; }
QPushButton#PrimaryBtn:pressed { background: $accent_pressed; }
QPushButton#PrimaryBtn:disabled { background: $disabled_bg; color: $disabled_text; border-color: $border_soft; }
QPushButton#SecondaryBtn { background: $surface_alt; border: 1px solid $border; color: $text_soft; padding: 8px 14px; }
QPushButton#SecondaryBtn:hover { background: $hover_bg; border-color: $border_hover; }
QPushButton#SecondaryBtn:disabled { background: $disabled_bg; color: $disabled_text; border-color: $border_soft; }
QPushButton#GhostBtn { color: $muted; padding: 7px 10px; }
QPushButton#GhostBtn:hover { color: $text; background: $hover_bg; }
QPushButton#GhostBtn:disabled { color: $disabled_text; }
QPushButton#DangerBtn { background: $danger_bg; border: 1px solid $danger_border; color: $error; padding: 8px 13px; }
QPushButton#DangerBtn:hover { background: $error_bg; border-color: $error; }
QPushButton#DangerGhost { color: $error; padding: 7px 10px; }
QPushButton#DangerGhost:hover { background: $error_bg; color: $error; }
QPushButton#LinkBtn { color: $accent_ink; padding: 3px 4px; font-size: 12px; }
QPushButton#LinkBtn:hover { color: $accent; background: transparent; }
QPushButton#TopSaveBtn { background: $accent_soft; border: 1px solid $accent_border; color: $accent_ink; padding: 8px 15px; }
QPushButton#TopSaveBtn:hover { background: $accent_soft_hover; border-color: $accent; }
QPushButton#TopSaveBtn:disabled { background: $disabled_bg; border-color: $border_soft; color: $disabled_text; }
QPushButton#TopOpenBtn { background: $accent; color: $accent_text; font-weight: 700; padding: 8px 16px; border: 1px solid $accent_hover; }
QPushButton#TopOpenBtn:hover { background: $accent_hover; }
QPushButton#NavBtn { text-align: left; padding: 11px 13px; border-radius: 10px; color: $muted; font-weight: 600; }
QPushButton#NavBtn:hover { background: $hover_bg; color: $text; }
QPushButton#NavBtn:checked { background: $accent_soft; color: $accent_ink; border: 1px solid $accent_border; font-weight: 700; }
QPushButton#SegmentBtn { background: transparent; color: $muted; padding: 6px 14px; border-radius: 7px; font-weight: 600; }
QPushButton#SegmentBtn:hover { color: $text; }
QPushButton#SegmentBtn:checked { background: $accent_soft; color: $accent_ink; border: 1px solid $accent_border; }
QPushButton#PresetBtn { background: $surface_alt; color: $muted; border: 1px solid $border_soft; padding: 5px 10px; border-radius: 7px; font-family: "Cascadia Mono"; font-size: 11px; font-weight: 600; }
QPushButton#PresetBtn:hover { background: $hover_bg; color: $text; border-color: $border_hover; }
QPushButton#PresetBtn:checked { background: $accent_soft; color: $accent_ink; border-color: $accent_border; }
QPushButton#IconBtn { padding: 6px; min-width: 28px; max-width: 30px; min-height: 28px; max-height: 30px; border-radius: 8px; }
QPushButton#IconBtn:hover { background: $hover_bg; }
QPushButton#ActionTile { background: $surface_alt; border: 1px solid $border; border-radius: 11px; text-align: left; padding: 10px 12px; color: $text_soft; font-weight: 600; }
QPushButton#ActionTile:hover { background: $hover_bg; border-color: $border_hover; }
QPushButton#ActionTile:disabled { color: $disabled_text; border-color: $border_soft; }
QPushButton#DestButton { background: $surface_alt; border: 1px solid $border; border-radius: 10px; padding: 0px; text-align: left; }
QPushButton#DestButton:hover { background: $hover_bg; border-color: $border_hover; }
QPushButton#DestButton:checked { background: $accent_soft; border: 1px solid $selected_border; }
QPushButton#ThemeCardButton { background: $surface_alt; border: 1px solid $border; border-radius: 11px; padding: 0px; text-align: left; }
QPushButton#ThemeCardButton:hover { background: $hover_bg; border-color: $border_hover; }
QPushButton#ThemeCardButton:checked { background: $accent_soft; border: 2px solid $selected_border; }
QPushButton#ColorButton { border: 1px solid $border_strong; border-radius: 8px; padding: 5px 10px; font-family: "Cascadia Mono"; font-weight: 700; min-height: 28px; }
QPushButton#ColorButton:hover { border-color: $accent; }

QLineEdit, QPlainTextEdit, QSpinBox, QComboBox {
    background: $input_bg; border: 1px solid $border; border-radius: 8px; padding: 7px 10px;
    color: $text; selection-background-color: $accent_soft_strong; selection-color: $text;
}
QLineEdit:hover, QPlainTextEdit:hover, QSpinBox:hover, QComboBox:hover { border-color: $border_hover; }
QLineEdit:focus, QPlainTextEdit:focus, QSpinBox:focus, QComboBox:focus { border-color: $accent; background: $input_focus; }
QLineEdit:disabled, QPlainTextEdit:disabled, QSpinBox:disabled, QComboBox:disabled { color: $disabled_text; background: $disabled_bg; border-color: $border_soft; }
QLineEdit#NameEdit { font-size: 18px; font-weight: 650; padding: 5px 8px; background: transparent; border-color: transparent; color: $text; }
QLineEdit#NameEdit:hover { border-color: $border; background: $input_bg; }
QLineEdit#NameEdit:focus { border-color: $accent; background: $input_focus; }
QLineEdit#IdentityEdit {
    font-family: "Cascadia Mono", "Consolas"; font-size: 12px; font-weight: 600; padding: 4px 6px;
    background: $input_bg; border: 1px solid $border; border-radius: 6px; min-height: 22px; color: $text;
}
QLineEdit#IdentityEdit:hover { border-color: $border_hover; }
QLineEdit#IdentityEdit:focus { border-color: $accent; background: $input_focus; }
QLineEdit#SearchEdit { padding-left: 12px; }
QSpinBox { padding-right: 26px; font-family: "Cascadia Mono", "Consolas"; font-weight: 600; }
QSpinBox::up-button, QSpinBox::down-button { subcontrol-origin: border; width: 22px; background: transparent; border: none; }
QSpinBox::up-button { subcontrol-position: top right; margin-top: 3px; margin-right: 3px; }
QSpinBox::down-button { subcontrol-position: bottom right; margin-bottom: 3px; margin-right: 3px; }
QSpinBox::up-button:hover, QSpinBox::down-button:hover { background: $hover_bg; border-radius: 4px; }
QSpinBox::up-arrow { image: url(ICONDIR/$chevron_up); width: 10px; height: 10px; }
QSpinBox::down-arrow { image: url(ICONDIR/$chevron_down); width: 10px; height: 10px; }
QComboBox { padding-right: 28px; }
QComboBox::drop-down { subcontrol-origin: border; subcontrol-position: top right; width: 28px; border: none; background: transparent; }
QComboBox::down-arrow { image: url(ICONDIR/$chevron_down); width: 12px; height: 12px; }
QComboBox QAbstractItemView { background: $surface; border: 1px solid $border_strong; border-radius: 8px; padding: 4px; color: $text; selection-background-color: $accent_soft; selection-color: $accent_ink; outline: none; }
QComboBox QAbstractItemView::item { padding: 7px 8px; min-height: 24px; }

QCheckBox { spacing: 8px; color: $text_soft; }
QCheckBox::indicator { width: 17px; height: 17px; border-radius: 5px; border: 1px solid $border_strong; background: $input_bg; }
QCheckBox::indicator:hover { border-color: $accent; }
QCheckBox::indicator:checked { background: $accent; border: 1px solid $accent_hover; image: url(ICONDIR/check-dark.svg); }
QScrollArea { border: none; background: transparent; }
QScrollArea > QWidget > QWidget { background: transparent; }
QScrollBar:vertical { background: transparent; width: 9px; margin: 2px; }
QScrollBar::handle:vertical { background: $scroll_handle; min-height: 30px; border-radius: 4px; }
QScrollBar::handle:vertical:hover { background: $scroll_handle_hover; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; background: transparent; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
QScrollBar:horizontal { background: transparent; height: 9px; margin: 2px; }
QScrollBar::handle:horizontal { background: $scroll_handle; min-width: 30px; border-radius: 4px; }
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0; background: transparent; }
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal { background: transparent; }

QTableWidget, QListWidget { background: transparent; border: none; gridline-color: transparent; selection-background-color: transparent; outline: none; }
QHeaderView { background: $table_head_bg; border: none; }
QTableWidget::item { border: none; padding: 0px; }
QTableWidget::item:selected { background: transparent; }
QHeaderView::section { background: $table_head_bg; border: none; color: $muted; padding: 8px 10px; font-size: 11px; font-weight: 600; }
QTableWidget#LibraryTable { background: $surface_alt; alternate-background-color: $surface_alt; border: none; border-radius: 8px; color: $text; }
QTableWidget#LibraryTable::item { padding: 0px 10px; border-bottom: 1px solid $table_row_border; }
QTableWidget#LibraryTable::item:hover { background: $hover_bg; }
QTableWidget#LibraryTable::item:selected { background: $accent_soft; color: $text; }
QTableWidget#LibraryTable QHeaderView::section { background: $table_head_bg; color: $muted; border-bottom: 1px solid $border; padding: 10px 10px; }
QTableCornerButton::section { background: transparent; border: none; }
QDialog { background: transparent; }
QDialog QWidget { font-size: 13px; }
QFileDialog { background: $bg; }
QMenu { background: $surface; border: 1px solid $border_strong; border-radius: 8px; padding: 5px; }
QMenu::item { padding: 7px 24px 7px 10px; color: $text; border-radius: 5px; }
QMenu::item:selected { background: $accent_soft; color: $accent_ink; }
QMenu::separator { height: 1px; background: $border; margin: 5px 8px; }
QMessageBox { background: $surface; }
QToolButton { background: $surface_alt; border: 1px solid $border; border-radius: 6px; padding: 4px; color: $text_soft; }
QToolButton:hover { background: $hover_bg; }
""")


def build_qss(theme: Theme | None = None) -> str:
    p = palette_for(theme) if theme is not None else current_palette()
    icon_dir = str(ICON_DIR).replace("\\", "/")
    p = dict(p)
    suffix = "-light" if p.get("kind") == "light" else ""
    p["chevron_up"] = f"chevron-up{suffix}.svg"
    p["chevron_down"] = f"chevron-down{suffix}.svg"
    text = _QSS_TEMPLATE.substitute(**p).replace("ICONDIR", icon_dir)
    return text


def theme_swatches(theme: Theme) -> list[str]:
    p = palette_for(theme)
    return [p["bg"], p["surface"], p["accent"], p["xmp"], p["expo"], p["text"]]
