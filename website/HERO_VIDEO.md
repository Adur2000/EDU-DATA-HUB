# Hero brand film — asset requirement

The homepage hero supports a brand film. It is **optional and CMS-driven**: upload
the film to **Control Tower → Website → Media library** with a `video/*` MIME
type and it replaces the hero screenshot automatically. The first image in the
same library becomes its poster; with no video, the hero keeps its existing
screenshot or built-in product mock.

Nothing else needs changing in code.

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
