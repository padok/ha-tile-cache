"""Tile cache icon: a rounded square cut into 2x2 tiles with gradients; one tile is a halftone.

python tools/make_icon.py custom_components/tile_cache/brand
"""

import sys

from PIL import Image, ImageChops, ImageDraw

S = 4  # supersampling
GREEN, TEAL, BLUE, VIOLET = (34, 211, 120), (20, 184, 200), (45, 105, 240), (140, 70, 235)
TILES = [(GREEN, TEAL), (TEAL, BLUE), (BLUE, VIOLET), (VIOLET, (190, 80, 235))]  # reading order; the last is dotted


def gradient(size, c1, c2):
    small = Image.new("RGB", (64, 64))
    px = small.load()
    for y in range(64):
        for x in range(64):
            t = (x + y) / 126
            px[x, y] = tuple(int(c1[i] + (c2[i] - c1[i]) * t) for i in range(3))
    return small.resize((size, size), Image.BICUBIC)


def halftone(n, x0, y0, t, coverage):
    """Mask of a 45 degree halftone over one tile: dot area follows coverage(u, v) with u, v in 0..1."""
    mask = Image.new("L", (n, n), 0)
    d = ImageDraw.Draw(mask)
    k = 11  # lattice cells per tile side
    h = t / k
    for a in range(-1, k + 1):
        for b in range(-1, k + 1):
            if (a + b) % 2:
                continue
            u, v = (a + 0.5) / k, (b + 0.5) / k
            c = max(0.0, min(1.0, coverage(u, v)))
            r = h * c**0.5  # r = h covers the cell: neighbouring dots merge into a solid area
            if r < h * 0.12:
                continue
            cx, cy = x0 + (a + 0.5) * h, y0 + (b + 0.5) * h
            d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=255)
    tile = Image.new("L", (n, n), 0)
    ImageDraw.Draw(tile).rectangle([x0, y0, x0 + t - 1, y0 + t - 1], fill=255)
    return ImageChops.multiply(mask, tile)


def icon(size):
    n = size * S
    pad, gap = round(n * 0.06), round(n * 0.07)
    t = (n - 2 * pad - gap) // 2
    # one rounded square for the outer corners; the gaps cut it into tiles with square inner corners
    outer = Image.new("L", (n, n), 0)
    ImageDraw.Draw(outer).rounded_rectangle([pad, pad, n - pad - 1, n - pad - 1], round(n * 0.12), fill=255)
    full = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    mask = Image.new("L", (n, n), 0)
    for i, (c1, c2) in enumerate(TILES):
        x0 = pad + (i % 2) * (t + gap)
        y0 = pad + (i // 2) * (t + gap)
        full.paste(gradient(t, c1, c2), (x0, y0))
        if i < 2:
            ImageDraw.Draw(mask).rectangle([x0, y0, x0 + t - 1, y0 + t - 1], fill=255)
        elif i == 2:  # solid next to the middle, dissolving into dots towards the outer corner (bottom left)
            dots = halftone(n, x0, y0, t, lambda u, v: 1.4 * max(0.0, 1 - ((1 - u) ** 2 + v**2) ** 0.5 / 1.3) ** 1.6)
            mask = ImageChops.lighter(mask, dots)
        else:  # newspaper halftone: dots largest in the middle, smaller towards the edges
            dots = halftone(
                n, x0, y0, t, lambda u, v: 0.3 * (1 - (abs(u - 0.5) * 2) ** 2) * (1 - (abs(v - 0.5) * 2) ** 2) + 0.03
            )
            mask = ImageChops.lighter(mask, dots)
    img = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    img.paste(full, (0, 0), ImageChops.multiply(mask, outer))
    return img.resize((size, size), Image.LANCZOS)


out = sys.argv[1]
icon(256).save(f"{out}/icon.png")
icon(512).save(f"{out}/icon@2x.png")
