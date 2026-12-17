"""Generate the app icon (1024x1024 PNG) from the web brand: navy rounded
square, inset border, serif "RS" — the same mark the UI header uses.

Run with any interpreter that has Pillow:  python3 make_icon.py
Output: icon.png next to this script (tauri turns it into the icon set).
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

SIZE = 1024
NAVY = (44, 74, 124, 255)        # --color-accent
NAVY_DEEP = (26, 46, 82, 255)
PAPER = (247, 249, 252, 255)

FONT_CANDIDATES = [
    "/usr/share/fonts/dejavu/DejaVuSerif-Bold.ttf",
    "/usr/share/fonts/liberation/LiberationSerif-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf",
    "/System/Library/Fonts/Supplemental/Times New Roman Bold.ttf",
    "C:/Windows/Fonts/timesbd.ttf",
]


def load_font(size: int) -> ImageFont.FreeTypeFont:
    for path in FONT_CANDIDATES:
        if Path(path).exists():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default(size=size)  # Pillow >= 10.1 ships a scalable font


def main() -> None:
    img = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Full-bleed rounded square.
    draw.rounded_rectangle([0, 0, SIZE - 1, SIZE - 1], radius=190, fill=NAVY)

    # Inset hairline border, like the header's RS badge.
    inset = 56
    draw.rounded_rectangle(
        [inset, inset, SIZE - 1 - inset, SIZE - 1 - inset],
        radius=150,
        outline=PAPER,
        width=14,
    )

    # Serif RS, optically centred (text bbox beats metrics for mixed glyphs).
    font = load_font(470)
    text = "RS"
    bbox = draw.textbbox((0, 0), text, font=font)
    width, height = bbox[2] - bbox[0], bbox[3] - bbox[1]
    x = (SIZE - width) / 2 - bbox[0]
    y = (SIZE - height) / 2 - bbox[1] - 14
    draw.text((x, y), text, font=font, fill=PAPER)

    out = Path(__file__).with_name("icon.png")
    img.save(out, "PNG")
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
