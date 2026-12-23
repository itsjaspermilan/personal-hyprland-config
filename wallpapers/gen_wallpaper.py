"""Generates the gradient wallpapers into ~/Pictures/Wallpapers (or the directory given as the first argument).

Each palette has a light and a dark variant, <name>-light.png and <name>-dark.png, so the wallpaper follows the
light/dark theme; hypr/scripts/theme.sh picks the variant and cycles between palettes. Needs ImageMagick.
"""
import math
import os
import subprocess
import sys

W, H = 1920, 1200
SMALL = 4  # render at 1/4 size; the gradients are smooth, so ImageMagick upscales them and adds fine noise

# name: {scheme: (top-left colour, bottom-right colour, [((x, y), blob colour, strength), ...])}
PALETTES = {
    "calm": {  # blue to lavender with pink and teal glows
        "light": ("c4d4ee", "ece6f6", [((0.78, 0.30), "f6d3de", 0.55), ((0.20, 0.80), "c6e6ef", 0.50)]),
        "dark": ("2b3a67", "8e7dbe", [((0.78, 0.30), "e7a6b8", 0.45), ((0.20, 0.80), "6fb1c8", 0.40)]),
    },
    "ember": {  # peach to rose
        "light": ("fde0c2", "f6c9dc", [((0.75, 0.25), "ffd3ad", 0.55), ((0.25, 0.85), "f1b8cc", 0.45)]),
        "dark": ("2d1424", "a34a4f", [((0.80, 0.25), "e8875a", 0.50), ((0.20, 0.75), "6a2a5a", 0.45)]),
    },
    "lagoon": {  # teal to blue
        "light": ("c3ece6", "c6d5f4", [((0.30, 0.25), "d8f6ea", 0.55), ((0.75, 0.80), "b4caf0", 0.45)]),
        "dark": ("0b2a36", "2b6c8a", [((0.30, 0.25), "3fa6a0", 0.45), ((0.75, 0.80), "1b3f78", 0.45)]),
    },
    "meadow": {  # green to gold
        "light": ("d3ecc8", "f3ebc3", [((0.80, 0.35), "eaf5c4", 0.55), ((0.15, 0.75), "c2e3d3", 0.45)]),
        "dark": ("13281c", "5e7a3a", [((0.80, 0.35), "b0a04a", 0.40), ((0.15, 0.75), "1f4a3a", 0.45)]),
    },
    "aurora": {  # green to violet
        "light": ("c8efdb", "dccff3", [((0.25, 0.30), "bfe9f0", 0.55), ((0.80, 0.70), "ecd2ef", 0.50)]),
        "dark": ("0c1d2c", "4a2f7a", [((0.25, 0.30), "2e9e7e", 0.45), ((0.80, 0.70), "7a3f8f", 0.45)]),
    },
    "sunset": {  # amber to violet
        "light": ("fbe3b8", "e2cdf1", [((0.70, 0.20), "fbd0c4", 0.55), ((0.30, 0.80), "f6e7b9", 0.45)]),
        "dark": ("24143c", "c0643e", [((0.70, 0.20), "e8a05a", 0.45), ((0.30, 0.80), "5a2a6a", 0.45)]),
    },
}


def rgb(hex_colour):
    return [int(hex_colour[i:i + 2], 16) for i in (0, 2, 4)]


def render(path, base0, base1, blobs):
    base0, base1 = rgb(base0), rgb(base1)
    blobs = [(pos, rgb(colour), strength) for pos, colour, strength in blobs]
    w, h = W // SMALL, H // SMALL
    buf = bytearray()
    for y in range(h):
        for x in range(w):
            u, v = x / w, y / h
            t = 0.55 * v + 0.45 * u
            c = [base0[k] + (base1[k] - base0[k]) * t for k in range(3)]
            for (cx, cy), col, a in blobs:
                weight = a * math.exp(-(((u - cx) ** 2) * 1.2 + ((v - cy) ** 2) * 2.2) * 5)
                c = [c[k] + (col[k] - c[k]) * weight for k in range(3)]
            buf += bytes(max(0, min(255, round(c[k]))) for k in range(3))
    header = b"P6\n%d %d\n255\n" % (w, h)
    # Upscale in 16 bits and add a little noise before reducing to 8 bits, so the gradient doesn't band.
    subprocess.run(["magick", "ppm:-", "-depth", "16", "-filter", "Mitchell", "-resize", f"{W}x{H}!",
                    "-attenuate", "0.15", "+noise", "Uniform", "-depth", "8", path],
                   input=header + bytes(buf), check=True)


out_dir = sys.argv[1] if len(sys.argv) > 1 else os.path.expanduser("~/Pictures/Wallpapers")
os.makedirs(out_dir, exist_ok=True)
for name, variants in PALETTES.items():
    for scheme, (base0, base1, blobs) in variants.items():
        render(os.path.join(out_dir, f"{name}-{scheme}.png"), base0, base1, blobs)
