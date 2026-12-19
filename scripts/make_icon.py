"""Draw the brand icon (a generic sun above a battery; no manufacturer logo)."""

from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parents[1] / "custom_components" / "solax_hybrid_modbus" / "brand"


def draw(size: int) -> Image.Image:
    s = size / 256
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((0, 0, size - 1, size - 1), radius=int(44 * s), fill=(14, 92, 99, 255))
    cx, cy, r = 128 * s, 92 * s, 34 * s
    for i in range(12):
        a = i * math.pi / 6
        x1, y1 = cx + math.cos(a) * 46 * s, cy + math.sin(a) * 46 * s
        x2, y2 = cx + math.cos(a) * 62 * s, cy + math.sin(a) * 62 * s
        d.line((x1, y1, x2, y2), fill=(255, 196, 0, 255), width=max(1, int(8 * s)))
    d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(255, 196, 0, 255))
    # Battery.
    bx0, by0, bx1, by1 = 70 * s, 170 * s, 186 * s, 222 * s
    d.rounded_rectangle((bx0, by0, bx1, by1), radius=int(8 * s), outline=(255, 255, 255, 255),
                        width=max(1, int(7 * s)))
    d.rectangle((bx1, 186 * s, bx1 + 10 * s, 206 * s), fill=(255, 255, 255, 255))
    for i in range(3):
        x0 = bx0 + (12 + i * 34) * s
        d.rectangle((x0, by0 + 12 * s, x0 + 24 * s, by1 - 12 * s), fill=(120, 220, 140, 255))
    return img


OUT.mkdir(parents=True, exist_ok=True)
draw(256).save(OUT / "icon.png", optimize=True)
draw(512).save(OUT / "icon@2x.png", optimize=True)
