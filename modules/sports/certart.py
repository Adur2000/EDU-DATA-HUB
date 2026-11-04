"""Small, dependency-light artwork for the printable certificates.

Everything is drawn with Pillow (already a project dependency) and returned as
a PNG data-URI, so the same markup renders identically in the browser preview
and inside the xhtml2pdf documents — no static files, no external services.
Results are cached per process.
"""
import base64
import io
import math
import os
from functools import lru_cache

from PIL import Image, ImageDraw, ImageFont

GOLD = (198, 158, 45)
GOLD_DARK = (150, 112, 20)
GOLD_LIGHT = (247, 226, 156)
CREAM = (253, 248, 232)
NAVY = (13, 43, 69)
GREEN = (19, 122, 82)


def _png_data_uri(image):
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode()


def _star(draw, cx, cy, outer, inner, fill, points=5, rotation=-math.pi / 2):
    coords = []
    for index in range(points * 2):
        radius = outer if index % 2 == 0 else inner
        angle = rotation + index * math.pi / points
        coords.append((cx + radius * math.cos(angle), cy + radius * math.sin(angle)))
    draw.polygon(coords, fill=fill)


@lru_cache(maxsize=4)
def seal_data_uri(size=220):
    """Gold rosette medal with a star — used as the official seal."""
    scale = 2
    s = size * scale
    image = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    cx = cy = s / 2

    # Scalloped rim
    scallop = s * 0.44
    for index in range(40):
        angle = index * (2 * math.pi / 40)
        x = cx + scallop * math.cos(angle)
        y = cy + scallop * math.sin(angle)
        r = s * 0.045
        draw.ellipse([x - r, y - r, x + r, y + r], fill=GOLD)

    draw.ellipse([cx - s * 0.41, cy - s * 0.41, cx + s * 0.41, cy + s * 0.41], fill=GOLD)
    draw.ellipse([cx - s * 0.345, cy - s * 0.345, cx + s * 0.345, cy + s * 0.345], fill=GOLD_LIGHT)
    draw.ellipse([cx - s * 0.315, cy - s * 0.315, cx + s * 0.315, cy + s * 0.315],
                 outline=GOLD_DARK, width=max(2, s // 90))
    draw.ellipse([cx - s * 0.26, cy - s * 0.26, cx + s * 0.26, cy + s * 0.26], fill=CREAM)

    _star(draw, cx, cy - s * 0.06, s * 0.14, s * 0.058, GOLD)
    # Laurel ticks under the star
    for direction in (-1, 1):
        for index in range(5):
            x = cx + direction * s * (0.06 + index * 0.035)
            y = cy + s * (0.1 + index * 0.012)
            r = s * 0.016
            draw.ellipse([x - r, y - r, x + r, y + r], fill=GREEN)
    return _png_data_uri(image)


@lru_cache(maxsize=2)
def trophy_data_uri():
    """Gold trophy with laurel branches — the centrepiece of the sports design."""
    scale = 2
    w, h = 280 * scale, 200 * scale
    image = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    cx = w / 2

    # Laurel branches
    for direction in (-1, 1):
        for index in range(7):
            angle = -0.55 * direction + index * 0.16 * direction
            radius = 34 * scale
            x = cx + direction * (62 * scale + index * 3 * scale)
            y = 92 * scale - index * 9 * scale
            leaf_w, leaf_h = 14 * scale, 7 * scale
            draw.ellipse([x - leaf_w, y - leaf_h, x + leaf_w, y + leaf_h],
                         fill=(35, 122, 74))
        draw.arc([cx - 108 * scale, 24 * scale, cx - 34 * scale, 150 * scale],
                 start=300, end=60, fill=(35, 122, 74), width=3 * scale)
        draw.arc([cx + 34 * scale, 24 * scale, cx + 108 * scale, 150 * scale],
                 start=120, end=240, fill=(35, 122, 74), width=3 * scale)

    # Handles
    draw.arc([cx - 78 * scale, 34 * scale, cx - 26 * scale, 100 * scale],
             start=90, end=270, fill=GOLD, width=9 * scale)
    draw.arc([cx + 26 * scale, 34 * scale, cx + 78 * scale, 100 * scale],
             start=270, end=90, fill=GOLD, width=9 * scale)

    # Cup
    cup_top, cup_bottom = 30 * scale, 112 * scale
    draw.polygon([
        (cx - 52 * scale, cup_top), (cx + 52 * scale, cup_top),
        (cx + 38 * scale, cup_bottom - 12 * scale),
        (cx - 38 * scale, cup_bottom - 12 * scale),
    ], fill=GOLD)
    draw.ellipse([cx - 52 * scale, cup_top - 7 * scale, cx + 52 * scale, cup_top + 7 * scale],
                 fill=GOLD_LIGHT)
    draw.ellipse([cx - 40 * scale, cup_bottom - 26 * scale, cx + 40 * scale, cup_bottom + 2 * scale],
                 fill=GOLD_DARK)
    draw.rectangle([cx - 52 * scale, cup_top + 4 * scale, cx + 52 * scale, cup_top + 10 * scale],
                   fill=GOLD_LIGHT)
    _star(draw, cx, (cup_top + cup_bottom) / 2 - 4 * scale, 16 * scale, 7 * scale, CREAM)

    # Stem and base
    draw.rectangle([cx - 9 * scale, cup_bottom - 2 * scale, cx + 9 * scale, 140 * scale], fill=GOLD)
    draw.rectangle([cx - 34 * scale, 138 * scale, cx + 34 * scale, 150 * scale], fill=GOLD_DARK)
    draw.rectangle([cx - 50 * scale, 150 * scale, cx + 50 * scale, 162 * scale], fill=GOLD)
    draw.rectangle([cx - 60 * scale, 162 * scale, cx + 60 * scale, 172 * scale], fill=GOLD_LIGHT)
    return _png_data_uri(image)


@lru_cache(maxsize=8)
def crest_data_uri(initial="S", navy=True):
    """Shield crest fallback when a school has not uploaded a logo."""
    scale = 2
    s = 92 * scale
    image = Image.new("RGBA", (s, s + 10 * scale), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    body = NAVY if navy else GREEN
    shield = [
        (10 * scale, 6 * scale), (s - 10 * scale, 6 * scale),
        (s - 10 * scale, s * 0.62), (s / 2, s + 4 * scale), (10 * scale, s * 0.62),
    ]
    draw.polygon(shield, fill=body)
    draw.polygon([(p[0], p[1] + 3 * scale) for p in shield], outline=GOLD)
    draw.ellipse([s * 0.28, 22 * scale, s * 0.72, 62 * scale], fill=GOLD)
    try:
        import reportlab

        font_path = os.path.join(os.path.dirname(reportlab.__file__), "fonts", "VeraBd.ttf")
        font = ImageFont.truetype(font_path, int(30 * scale))
        text = (initial or "S").upper()[:1]
        box = draw.textbbox((0, 0), text, font=font)
        draw.text(((s - (box[2] - box[0])) / 2, (s - (box[3] - box[1])) / 2),
                  text, font=font, fill=CREAM)
    except Exception:
        pass
    return _png_data_uri(image)


@lru_cache(maxsize=512)
def qr_data_uri(data, scale=6, border=3):
    """QR code for the public verification URL, as a PNG data-URI."""
    from reportlab.graphics.barcode.qrencoder import QRCode, QRErrorCorrectLevel

    matrix = None
    for version in range(1, 16):
        try:
            code = QRCode(version, QRErrorCorrectLevel.M)
            code.addData(data)
            code.make()
            matrix = code.modules
            break
        except Exception:
            continue
    if not matrix:
        return ""

    modules = len(matrix)
    size = (modules + border * 2) * scale
    image = Image.new("1", (size, size), 1)
    pixels = image.load()
    for y, row in enumerate(matrix):
        for x, cell in enumerate(row):
            if cell:
                for dy in range(scale):
                    for dx in range(scale):
                        pixels[(x + border) * scale + dx, (y + border) * scale + dy] = 0
    return _png_data_uri(image.convert("L"))
