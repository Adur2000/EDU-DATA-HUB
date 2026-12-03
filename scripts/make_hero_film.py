"""Render the public site's hero film from three photographic stills.

The hero needs moving pictures, and the project has no school footage of its
own. This takes the three illustrative stills in
``website/static/video/frames`` — a campus corridor, a classroom and a
school football match — and turns each into a slow camera move, cross-fading
between them. The result is a muted, loopable cover film (1280x720, H.264, no
audio) plus a poster frame taken from the first shot.

The stills are illustrations, not photographs of any real school. Replace
``frames/*.jpg`` and re-run to rebuild:

    .venv/bin/python scripts/make_hero_film.py

A video uploaded in Control Tower → Media still takes priority over this file.
"""

from __future__ import annotations

import pathlib
import subprocess

import imageio_ffmpeg

ROOT = pathlib.Path(__file__).resolve().parent.parent
VIDEO = ROOT / "website" / "static" / "video"
FRAMES = VIDEO / "frames"
OUT = VIDEO / "hero-film.mp4"
POSTER = VIDEO / "hero-film-poster.jpg"

FPS = 25
SHOT_FRAMES = 160          # 6.4 s per shot
FADE = 1.0                 # cross-fade, in seconds


def build_filter() -> str:
    """One slow push-in or pull-out per shot, then cross-fade the chain."""
    moves = [
        # push in, centred
        "zoompan=z='1+0.07*on/{d}':x='(iw-iw/zoom)/2':y='(ih-ih/zoom)/2'"
        ":d={d}:s=1280x720:fps={fps}",
        # pull out from the classroom
        "zoompan=z='1.07-0.07*on/{d}':x='(iw-iw/zoom)/2':y='(ih-ih/zoom)/2'"
        ":d={d}:s=1280x720:fps={fps}",
        # push in on the match, weighted towards the action
        "zoompan=z='1+0.07*on/{d}':x='(iw-iw/zoom)/2':y='(ih-ih/zoom)/3'"
        ":d={d}:s=1280x720:fps={fps}",
    ]
    parts = []
    for i, move in enumerate(moves):
        # Lift the exposure and sharpen a touch: the hero sits on a light page
        # now, so the pictures have to read bright, not cinematic-dark.
        parts.append(
            f"[{i}:v]scale=1920:1080:force_original_aspect_ratio=increase,"
            f"crop=1920:1080,setsar=1,"
            "eq=brightness=0.045:contrast=1.05:saturation=1.14,"
            "unsharp=5:5:0.7:5:5:0.0,"
            + move.format(d=SHOT_FRAMES, fps=FPS)
            + ",format=yuv420p[v%d]" % i
        )

    shot = SHOT_FRAMES / FPS
    first = round(shot - FADE, 3)
    second = round(first + shot - FADE, 3)
    parts.append(
        f"[v0][v1]xfade=transition=fade:duration={FADE}:offset={first}[x1]"
    )
    parts.append(
        f"[x1][v2]xfade=transition=fade:duration={FADE}:offset={second}[vout]"
    )
    return ";".join(parts)


def main() -> None:
    shots = [FRAMES / name for name in ("campus.jpg", "classroom.jpg", "sport.jpg")]
    missing = [str(p) for p in shots if not p.exists()]
    if missing:
        raise SystemExit("Missing hero stills: " + ", ".join(missing))

    cmd = [imageio_ffmpeg.get_ffmpeg_exe(), "-y"]
    for shot in shots:
        cmd += ["-i", str(shot)]
    cmd += [
        "-filter_complex", build_filter(),
        "-map", "[vout]",
        "-an",
        "-c:v", "libx264",
        "-preset", "medium",
        "-crf", "23",
        "-pix_fmt", "yuv420p",
        "-movflags", "+faststart",
        str(OUT),
    ]
    print("rendering", OUT.name)
    subprocess.run(cmd, check=True)

    subprocess.run([
        imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-ss", "1.2", "-i", str(OUT),
        "-frames:v", "1", "-q:v", "4", str(POSTER),
    ], check=True)

    print(f"{OUT.name}: {OUT.stat().st_size / 1e6:.2f} MB")
    print(f"{POSTER.name}: {POSTER.stat().st_size / 1e3:.0f} KB")


if __name__ == "__main__":
    main()
