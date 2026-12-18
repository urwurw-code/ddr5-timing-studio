"""Сгенерировать статические SVG-ресурсы и иконку приложения."""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parent.parent
ICONS = ROOT / "src" / "ddr5studio" / "assets" / "icons"
ASSETS = ROOT / "src" / "ddr5studio" / "assets"


def write_static_icons() -> None:
    ICONS.mkdir(parents=True, exist_ok=True)
    for name, body in {
        "chevron-down": '<path d="m6 9 6 6 6-6"/>',
        "chevron-up": '<path d="m6 15 6-6 6 6"/>',
        "check-dark": '<path d="m5 12 4.5 4.5L19 6.5"/>',
    }.items():
        color = "#071B18" if name == "check-dark" else "#AFC6E3"
        width = "2.6" if name == "check-dark" else "2"
        ICONS.joinpath(f"{name}.svg").write_text(
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
            f'stroke="{color}" stroke-width="{width}" stroke-linecap="round" stroke-linejoin="round">{body}</svg>',
            encoding="utf-8",
        )


def draw_logo(size: int = 1024) -> Image.Image:
    """Немного объёмный знак: тёмный чип + мятная рамка и две полосы памяти."""
    s = 4
    n = size * s
    im = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    # shadow
    sh = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    sd = ImageDraw.Draw(sh)
    sd.rounded_rectangle((n * 0.11, n * 0.14, n * 0.89, n * 0.92), radius=int(n * 0.19), fill=(0, 0, 0, 160))
    sh = sh.filter(ImageFilter.GaussianBlur(n * 0.035))
    im.alpha_composite(sh)
    # outer tile
    d.rounded_rectangle((n * 0.07, n * 0.06, n * 0.93, n * 0.92), radius=int(n * 0.2), fill=(11, 28, 43))
    d.rounded_rectangle(
        (n * 0.07, n * 0.06, n * 0.93, n * 0.92),
        radius=int(n * 0.2),
        outline=(73, 213, 190),
        width=int(n * 0.018),
    )
    # inner recessed chip
    d.rounded_rectangle((n * 0.235, n * 0.225, n * 0.765, n * 0.755), radius=int(n * 0.085), fill=(13, 42, 52))
    d.rounded_rectangle(
        (n * 0.235, n * 0.225, n * 0.765, n * 0.755),
        radius=int(n * 0.085),
        outline=(58, 175, 161),
        width=int(n * 0.011),
    )
    # pins
    pin_w, pin_h = int(n * 0.025), int(n * 0.085)
    for i in range(5):
        pos = n * (0.305 + i * 0.098)
        d.rounded_rectangle((pos, n * 0.145, pos + pin_w, n * 0.225), radius=pin_w // 2, fill=(81, 227, 194))
        d.rounded_rectangle((pos, n * 0.755, pos + pin_w, n * 0.835), radius=pin_w // 2, fill=(81, 227, 194))
    for i in range(3):
        pos = n * (0.32 + i * 0.145)
        d.rounded_rectangle((n * 0.15, pos, n * 0.235, pos + pin_w), radius=pin_w // 2, fill=(81, 227, 194))
        d.rounded_rectangle((n * 0.765, pos, n * 0.85, pos + pin_w), radius=pin_w // 2, fill=(81, 227, 194))
    # "D5" custom geometry
    mint = (117, 245, 219)
    ink = (218, 255, 248)
    # D
    d.line([(n * 0.33, n * 0.37), (n * 0.33, n * 0.62)], fill=ink, width=int(n * 0.045))
    d.arc((n * 0.30, n * 0.34, n * 0.53, n * 0.65), 270, 90, fill=ink, width=int(n * 0.045))
    # small pulse between
    d.line([(n * 0.475, n * 0.5), (n * 0.52, n * 0.5)], fill=mint, width=int(n * 0.018))
    # 5
    pts_top = [(n * 0.69, n * 0.37), (n * 0.565, n * 0.37), (n * 0.555, n * 0.495)]
    d.line(pts_top, fill=mint, width=int(n * 0.045), joint="curve")
    d.arc((n * 0.54, n * 0.44, n * 0.72, n * 0.65), 250, 200, fill=mint, width=int(n * 0.045))
    # tiny highlight dot
    d.ellipse((n * 0.81, n * 0.15, n * 0.835, n * 0.175), fill=mint)
    return im.resize((size, size), Image.Resampling.LANCZOS)


def main() -> None:
    write_static_icons()
    ASSETS.mkdir(parents=True, exist_ok=True)
    logo = draw_logo(1024)
    logo.save(ASSETS / "logo.png")
    logo.save(ASSETS / "logo.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    print("Assets written to", ASSETS)


if __name__ == "__main__":
    main()

