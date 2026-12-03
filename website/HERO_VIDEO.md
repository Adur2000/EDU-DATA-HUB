# Hero brand film

The hero is a full-bleed cover film: the picture fills the section and the
headline, lead and Book a Demo button sit on a dark gradient over it.

## What ships today

`website/static/video/hero-film.mp4` — 17 seconds, 1280×720, H.264, no audio,
2 MB — a slow camera move across three stills (a campus corridor, a lesson in
progress and a school football match for EduSport), cross-faded. It is
**illustrative**: the stills are generated images, not footage of any real
school, and the hero says so in small print. Source stills live in
`website/static/video/frames/`; rebuild with:

```bash
.venv/bin/python scripts/make_hero_film.py
```

The film pauses for visitors who ask for reduced motion, and the round button
in the bottom-right corner pauses or resumes it.

## Replacing it with your own footage

Uploading a `video/*` file to **Control Tower → Website → Media library**
replaces the shipped film automatically — no code change. The first image in
the same library becomes its poster.

## What the film should be

- **Treatment:** black-and-white, cinematic, observational. Real classrooms,
  not staged stock footage.
- **Cast:** Black and White teachers and students, together, in authentic
  teaching and learning moments — a balanced, respectful representation of the
  school community EduData Hub serves.
- **Story beats:** a teacher preparing a lesson → students collaborating →
  a lesson being taught and reflected on → a result or report being shared with
  a family → the wider school day (sports, meals, leadership).
- **Message:** education is a universal human experience, and EduData Hub is
  built for Africa and the world.
- **No:** logos of other products, identifiable student records, exam marks or
  fee figures on screen, or unlicensed music.

## Technical specification

| Item | Requirement |
| --- | --- |
| Length | 20–45 seconds, loopable (ends where it starts) |
| Resolution | 1920×1200 (16:10) or 1920×1080; the player crops with `object-fit: cover` |
| Format | MP4 (H.264) primary, WebM optional |
| Size | ≤ 6 MB for the hero copy; provide a 1080p and a 720p version if possible |
| Audio | None required — the player is muted by default and the soundtrack is stripped |
| Poster | A black-and-white still (JPG, ~1600 px wide) uploaded as an image in the same library |
| Captions | Not needed (no dialogue); if dialogue is added, supply a VTT file |

## Behaviour already implemented

- Muted, inline, looping playback (`playsinline`, `muted`, `loop`).
- Native controls are always visible, so anyone can pause or replay.
- Playback is skipped when the visitor prefers reduced motion, and the player
  responds if that preference changes.
- If autoplay is blocked by the browser, the poster and controls remain usable.
- A plain download link is offered when the browser cannot play the file.

## Licensing

Use only footage the company owns or has licensed for web use, with model
releases for every identifiable person. Record the licence and the shoot date in
the Control Tower media entry's name or a companion note.

---

## Status

The player is implemented and verified: with a `video/*` item in the media
library the hero renders `<video>` with the school's own poster, visible
controls, muted looping, a download fallback, and it stays paused for visitors
who prefer reduced motion. Without a film it falls back to a screenshot, then
to the built-in product mock.

**No film has been shot yet.** Nothing in this repository invents footage of a
real school — the beats above are the brief for the shoot. Once the cut exists,
upload it in Control Tower → Website → Media and it goes live on the next
request; no code change is needed.
