# SPDX-License-Identifier: Apache-2.0
"""Draws piloto-title.png, piloto-p.png and tools/icon-galley.png, the repository's avatar on Gitea,
in the drome family's form, after icons.py and titles.py of drome's tools/python/titles: a disc of
black figure on terracotta, then the name in Palatino Linotype Bold with a line under it. piloto's figure is a galley with its steering oar, the pilot's.

    python tools/artwork.py        # Windows, for its Palatino; needs Pillow"""
import math
import random
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

HERE = Path(__file__).resolve().parents[1]
FONT = "C:/Windows/Fonts/palab.ttf"
S = 2400
C = S / 2
TERRA, BLACK, CREAM = (212, 92, 42, 255), (26, 22, 20, 255), (236, 214, 176, 255)
INK = (212, 89, 41)
K, CAP, BASE, GAP, START, H = 4, 97, 115, 27, 190, 150


def curve(p0, p1, p2, n=60):
    return [tuple((1 - t) ** 2 * a + 2 * t * (1 - t) * b + t * t * c for a, b, c in zip(p0, p1, p2))
            for t in (i / n for i in range(n + 1))]


def galley():
    im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)

    def circle(x, y, r, **how):
        d.ellipse((x - r, y - r, x + r, y + r), **how)

    R = C - 4
    circle(C, C, R, fill=TERRA)
    circle(C, C, R * 0.955, fill=BLACK)
    circle(C, C, R * 0.895, outline=CREAM, width=7)
    circle(C, C, R * 0.845, outline=CREAM, width=7)
    f = R * 0.78
    circle(C, C, f, fill=TERRA)

    def at(x, y):
        return C + f * x, C + f * y

    def line(points, fill, width):
        d.line([at(*p) for p in points], fill=fill, width=width, joint="curve")

    # The mast, the yard and the sail, full of wind.
    line([(0.04, -0.74), (0.04, 0.3)], BLACK, 34)
    line([(-0.46, -0.6), (0.54, -0.6)], BLACK, 34)
    sail = curve((-0.42, -0.58), (-0.24, -0.2), (-0.38, 0.12)) + curve((-0.38, 0.12), (0.08, 0.24), (0.5, 0.12)) \
        + curve((0.5, 0.12), (0.66, -0.2), (0.5, -0.58))
    d.polygon([at(*p) for p in sail], fill=BLACK)
    for x, bend in ((-0.18, 0.1), (0.05, 0.12), (0.28, 0.14)):
        line(curve((x, -0.55), (x + bend, -0.2), (x, 0.14)), CREAM, 10)
    # The hull: its stern curling up at the left, its ram low at the right.
    hull = curve((-0.62, 0.02), (-0.78, 0.34), (-0.4, 0.34)) + [(0.5, 0.34), (0.62, 0.2), (0.68, 0.36), (0.82, 0.48)] \
        + curve((0.82, 0.48), (0.5, 0.62), (0.1, 0.62)) + curve((0.1, 0.62), (-0.8, 0.66), (-0.74, 0.1))
    d.polygon([at(*p) for p in hull], fill=BLACK)
    line(curve((-0.68, 0.12), (-0.72, -0.16), (-0.5, -0.12)), BLACK, 54)
    line([(-0.5, 0.42), (0.62, 0.42)], CREAM, 10)
    x, y = at(0.6, 0.485)
    circle(x, y, f * 0.05, fill=CREAM)
    circle(x, y, f * 0.022, fill=BLACK)
    # The steering oar, over the hull and into the water.
    line([(-0.36, 0.2), (-0.62, 0.7)], CREAM, 62)
    line([(-0.36, 0.2), (-0.62, 0.7)], BLACK, 34)
    blade = [(-0.52, 0.5), (-0.46, 0.56), (-0.58, 0.8), (-0.68, 0.76)]
    d.polygon([at(*p) for p in blade], fill=BLACK)
    d.line([at(*p) for p in blade + blade[:1]], fill=CREAM, width=12, joint="curve")
    # The sea.
    line([(x / 100, 0.72 + 0.025 * math.sin(x / 100 * 22)) for x in range(-40, 61)], BLACK, 20)

    # A little unevenness, as fired clay has.
    random.seed(7)
    small = Image.new("L", (S // 16, S // 16))
    small.putdata([random.randint(112, 144) for _ in range((S // 16) ** 2)])
    texture = small.resize((S, S), Image.BICUBIC).filter(ImageFilter.GaussianBlur(6))
    light = Image.composite(Image.new("RGB", (S, S), "white"), Image.new("RGB", (S, S), "black"), texture)
    out = Image.blend(im.convert("RGB"), light, 0.045)
    out.putalpha(im.getchannel("A"))
    return out


def font():
    for size in range(200, 900):
        f = ImageFont.truetype(FONT, size)
        _, top, _, bottom = f.getbbox("R", anchor="ls")
        if bottom - top >= CAP * K:
            return f


def glyph(ch, f):
    im = Image.new("L", (400 * K, H * K), 0)
    ImageDraw.Draw(im).text((100 * K, BASE * K), ch, font=f, fill=255, anchor="ls")
    left, _, right, _ = im.getbbox()
    im = im.crop((left // K * K, 0, ((right - 1) // K + 1) * K, H * K))
    return im.resize((im.width // K, H), Image.LANCZOS)


def inked(alpha):
    im = Image.new("RGBA", alpha.size, INK + (0,))
    im.putalpha(alpha)
    return im


def main():
    f = font()
    letters, x, spans = [glyph(ch, f) for ch in "ΠILOTO"], START, []
    for g in letters:
        spans.append((x, g))
        x += g.width + GAP - 1
    end = spans[-1][0] + letters[-1].width - 1
    alpha = Image.new("L", (end + 5, H), 0)
    for x, g in spans:
        alpha.paste(g, (x, 0))
    ImageDraw.Draw(alpha).rectangle((START - 2, 137, end + 3, 145), fill=255)
    title = inked(alpha)
    icon = galley()
    title.alpha_composite(icon.resize((153, H), Image.LANCZOS))
    title.save(HERE / "piloto-title.png")
    icon.resize((600, 600), Image.LANCZOS).save(HERE / "tools" / "icon-galley.png")
    inked(letters[0].crop((0, letters[0].getbbox()[1], letters[0].width, letters[0].getbbox()[3]))).save(
        HERE / "piloto-p.png")
    return title.size


if __name__ == "__main__":
    print(main())
