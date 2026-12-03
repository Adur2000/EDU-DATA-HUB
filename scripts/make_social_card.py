"""Render the public site's social preview card (1200x630) from brand assets.

Reuses the shipped logo and the site's own palette; invents no imagery.
Run from the project root:  python scripts/make_social_card.py
"""

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
LOGO = ROOT / "results" / "static" / "images" / "EduData Hub logo design.png"
OUT = ROOT / "website" / "static" / "images" / "edudatahub-social-card.png"
FONT_BOLD = ROOT / ".venv/lib/python3.12/site-packages/reportlab/fonts/VeraBd.ttf"
FONT_SANS = ROOT / ".venv/lib/python3.12/site-packages/reportlab/fonts/Vera.ttf"

W, H = 1200, 630
DEEP = (6, 21, 52)          # --brand-deep end of the hero gradient
BLUE = (17, 87, 211)        # --brand
MID = (11, 47, 116)
GREEN = (56, 211, 159)      # --gold-bright
PAPER = (233, 241, 254)     # --brand-tint
MUTED = (169, 196, 232)


def gradient(size, start, end):
    """Diagonal gradient, same direction as the hero on the site."""
    w, h = size
    base = Image.new("RGB", (w, h), start)
    top = Image.new("RGB", (w, h), end)
    mask = Image.new("L", (w, h))
    px = mask.load()
    for y in range(h):
        for x in range(w):
            px[x, y] = int(255 * min(1.0, (x / w * 0.55 + y / h * 0.45)))
    base.paste(top, (0, 0), mask)
    return base


def glow(img, centre, radius, colour, alpha):
    """Soft radial highlight, matching the hero's radial gradients."""
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    cx, cy = centre
    steps = 34
    for i in range(steps, 0, -1):
        r = radius * i / steps
        a = int(alpha * (1 - i / steps) ** 1.6)
        d.ellipse([cx - r, cy - r * 0.9, cx + r, cy + r * 0.9], fill=colour + (a,))
    return Image.alpha_composite(img.convert("RGBA"), layer)


def main():
    img = gradient((W, H), DEEP, MID)
    img = glow(img, (980, 60), 460, BLUE, 235)
    img = glow(img, (110, 620), 420, GREEN, 90)
    img = img.convert("RGB")
    draw = ImageDraw.Draw(img)

    # Hairline frame keeps the card reading as a designed surface on light feeds.
    draw.rounded_rectangle([36, 36, W - 36, H - 36], radius=26,
                           outline=(255, 255, 255, 40), width=1)

    # Logo + wordmark, exactly as the header shows them.
    logo = Image.open(LOGO).convert("RGBA")
    logo.thumbnail((96, 96), Image.LANCZOS)
    img.paste(logo, (78, 74), logo)
    bold = lambda s: ImageFont.truetype(str(FONT_BOLD), s)
    sans = lambda s: ImageFont.truetype(str(FONT_SANS), s)
    draw.text((190, 84), "EduData Hub", font=bold(38), fill=(255, 255, 255))
    draw.text((192, 132), "SCHOOL INTELLIGENCE PLATFORM",
              font=sans(15), fill=(150, 186, 235))

    # Headline: the hero's own words, with the paid-off phrase in brand green.
    head = bold(66)
    draw.text((78, 232), "Your school, finally", font=head, fill=(255, 255, 255))
    draw.text((78, 306), "on one page.", font=head, fill=GREEN)

    draw.text((80, 412),
              "Curriculum · Results · Fees · Attendance · Analytics",
              font=sans(26), fill=MUTED)

    # Bottom rule + domain, so the card always names where it leads.
    draw.line([(80, 500), (W - 80, 500)], fill=(255, 255, 255, 40), width=1)
    draw.text((80, 522), "One secure platform for schools that run on data",
              font=sans(21), fill=PAPER)
    domain = "edudatahub.app"
    dw = draw.textlength(domain, font=bold(21))
    draw.text((W - 80 - dw, 522), domain, font=bold(21), fill=GREEN)

    OUT.parent.mkdir(parents=True, exist_ok=True)
    img.save(OUT, "PNG", optimize=True)
    print(f"wrote {OUT.relative_to(ROOT)} ({OUT.stat().st_size / 1024:.0f} KB)")


if __name__ == "__main__":
    main()
