"""Tile cache icon: a rounded square cut into 2x2 tiles with gradients; one tile is a halftone.

python tools/make_icon.py custom_components/tile_cache/brand
"""

import math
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


def halftone(n, x0, y0, t, coverage, outer):
    """Mask of a 45 degree halftone over one tile: dot area follows coverage(u) with u = 0..1 left to right.

    Dots only shrink at the tile edges, so every dot there is whole and the edge stays clean.
    """
    mask = Image.new("L", (n, n), 0)
    d = ImageDraw.Draw(mask)
    k = 16  # lattice cells per tile side
    h = t / k
    for a in range(-1, k + 1):
        for b in range(-1, k + 1):
            if (a + b) % 2:
                continue
            c = max(0.0, min(1.0, coverage(min(max((a + 0.5) / k, 0.0), 1.0))))
            inside = 0 <= a < k and 0 <= b < k
            if c <= math.pi / 4 and not inside:
                continue  # merged dots run past the edge and are cut straight; separate dots stay inside
            # each dot owns 2 h^2: area pi r^2 = c * 2 h^2 while dots stand apart; above pi/4 they merge,
            # and at r = h the holes close
            if c <= math.pi / 4:
                r = h * (2 * c / math.pi) ** 0.5
                edge = min(a + 0.5, b + 0.5, k - a - 0.5, k - b - 0.5) * h  # centre to the nearest tile edge
                r = min(r, edge)  # separate dots at the edge stay whole
                cx, cy = x0 + (a + 0.5) * h, y0 + (b + 0.5) * h
                # in the rounded outer corner, dots shrink to their distance from the curve: tiny dots trace it
                pad, rad = round(n * 0.06), round(n * 0.12)
                ccx, ccy = n - pad - rad, n - pad - rad  # centre of the bottom right corner arc
                if cx > ccx and cy > ccy:
                    dist = math.hypot(cx - ccx, cy - ccy)
                    r = min(r, rad - dist - h * 0.04)
                    if r < h * 0.14:
                        if dist > rad + h * 0.8:
                            continue
                        # just outside or on the curve: a very small dot pulled onto it
                        s = (rad - h * 0.2) / dist
                        cx, cy = ccx + (cx - ccx) * s, ccy + (cy - ccy) * s
                        r = h * 0.13
                        d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=255)
                        continue
            else:
                r = h * (0.5**0.5 + (1 - 0.5**0.5) * (c - math.pi / 4) / (1 - math.pi / 4))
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
        else:  # the bottom row is loading into the cache: 100 % to 75 % on the left, 75 % to 25 % on the right
            cover = (lambda u: 1.0 - 0.25 * u) if i == 2 else (lambda u: 0.75 - 0.5 * u)
            mask = ImageChops.lighter(mask, halftone(n, x0, y0, t, cover, outer))
    img = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    img.paste(full, (0, 0), ImageChops.multiply(mask, outer))
    return img.resize((size, size), Image.LANCZOS)


out = sys.argv[1]
icon(256).save(f"{out}/icon.png")
icon(512).save(f"{out}/icon@2x.png")
