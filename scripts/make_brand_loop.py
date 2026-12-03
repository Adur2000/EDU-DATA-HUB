"""Build the hero brand film: a 12-second, muted, looping brand sting.

It is made from assets the project already ships — the logo, the hero
headline and the site palette — and contains no footage of people or schools.
Replace it with a real shoot by uploading a video in Control Tower → Media;
the CMS film takes priority over this file.

Run from the project root:  python scripts/make_brand_loop.py
"""

import subprocess
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

import imageio_ffmpeg

ROOT = Path(__file__).resolve().parent.parent
LOGO = ROOT / "results" / "static" / "images" / "EduData Hub logo design.png"
OUT_DIR = ROOT / "website" / "static" / "video"
POSTER = OUT_DIR / "brand-loop-poster.jpg"
FILM = OUT_DIR / "brand-loop.mp4"
FONT_BOLD = ROOT / ".venv/lib/python3.12/site-packages/reportlab/fonts/VeraBd.ttf"
FONT_SANS = ROOT / ".venv/lib/python3.12/site-packages/reportlab/fonts/Vera.ttf"

W, H = 1920, 1080


def gradient(size, start, end):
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
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    cx, cy = centre
    for i in range(34, 0, -1):
        r = radius * i / 34
        a = int(alpha * (1 - i / 34) ** 1.6)
        d.ellipse([cx - r, cy - r * 0.9, cx + r, cy + r * 0.9], fill=colour + (a,))
    return Image.alpha_composite(img.convert("RGBA"), layer)


def poster():
    img = gradient((W, H), (6, 21, 52), (11, 47, 116))
    img = glow(img, (1560, 120), 720, (17, 87, 211), 235)
    img = glow(img, (180, 1020), 640, (56, 211, 159), 85)
    img = img.convert("RGB")
    draw = ImageDraw.Draw(img)

    logo = Image.open(LOGO).convert("RGBA")
    logo.thumbnail((132, 132), Image.LANCZOS)
    img.paste(logo, (128, 108), logo)
    bold = lambda s: ImageFont.truetype(str(FONT_BOLD), s)
    sans = lambda s: ImageFont.truetype(str(FONT_SANS), s)
    draw.text((292, 120), "EduData Hub", font=bold(52), fill=(255, 255, 255))
    draw.text((296, 184), "SCHOOL INTELLIGENCE PLATFORM", font=sans(22), fill=(150, 186, 235))

    draw.text((128, 400), "Your school, finally", font=bold(96), fill=(255, 255, 255))
    draw.text((128, 508), "on one page.", font=bold(96), fill=(56, 211, 159))
    draw.text((130, 650),
              "Curriculum · Results · Fees · Attendance · Analytics",
              font=sans(34), fill=(169, 196, 232))
    draw.line([(130, 800), (W - 130, 800)], fill=(255, 255, 255), width=1)
    draw.text((130, 836), "One secure platform for schools that run on data",
              font=sans(28), fill=(233, 241, 254))
    draw.text((W - 130 - draw.textlength("edudatahub.app", font=bold(28)), 836),
              "edudatahub.app", font=bold(28), fill=(56, 211, 159))

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    img.save(POSTER, "JPEG", quality=88, optimize=True)
    return POSTER


def film(poster_path):
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    # Slow push-in over the still, 1 s fade in / 1 s fade out, no audio track.
    cmd = [
        ffmpeg, "-y", "-loop", "1", "-i", str(poster_path),
        "-vf",
        "zoompan=z='min(zoom+0.00045,1.10)':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
        ":d=300:s=1280x720:fps=25,fade=t=in:st=0:d=1,fade=t=out:st=11:d=1",
        "-t", "12", "-c:v", "libx264", "-preset", "medium", "-crf", "26",
        "-pix_fmt", "yuv420p", "-an", "-movflags", "+faststart", str(FILM),
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return FILM


if __name__ == "__main__":
    p = poster()
    f = film(p)
    print(f"poster: {p.relative_to(ROOT)} ({p.stat().st_size / 1024:.0f} KB)")
    print(f"film:   {f.relative_to(ROOT)} ({f.stat().st_size / 1024:.0f} KB)")
