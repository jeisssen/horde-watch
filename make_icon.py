"""Turns an emblem on a flat dark background into a transparent icon.png and icon.ico.

Usage: python make_icon.py <source image>
"""

import sys
from pathlib import Path

from PIL import Image

src = Image.open(sys.argv[1]).convert("RGB")
w, h = src.size
px = src.load()

bg = px[2, 2]  # background colour, sampled from a corner
# emblem colour: the most saturated red in the image
fg = max((px[x, y] for y in range(0, h, 3) for x in range(0, w, 3)), key=lambda c: c[0] - (c[1] + c[2]) / 2)
span = fg[0] - bg[0]

out = Image.new("RGBA", (w, h))
op = out.load()
for y in range(h):
    for x in range(w):
        # each pixel is a blend of emblem and background: recover how much emblem
        # /0.85 so the body of the emblem is fully opaque, only its edges fade
        a = max(0.0, min(1.0, (px[x, y][0] - bg[0]) / span / 0.85))
        a = 0.0 if a < 0.08 else a  # drop compression noise in the background
        op[x, y] = (*fg, round(a * 255))

out = out.crop(out.getbbox())
side = round(max(out.size) * 1.06)
square = Image.new("RGBA", (side, side), (0, 0, 0, 0))
square.paste(out, ((side - out.width) // 2, (side - out.height) // 2))
square = square.resize((256, 256), Image.LANCZOS)

here = Path(__file__).parent
square.save(here / "icon.png")
square.save(here / "icon.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
print("background", bg, "emblem", fg, "->", here / "icon.png")
