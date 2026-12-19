"""Create temporary placeholder pictures for missing account photos.

The restored database still points at pictures that were uploaded before
the workspace lost its media folder. Until the real files are uploaded
again, this command writes a neutral placeholder image at each missing
account path. It never overwrites an existing file and never changes a
database field, so uploading a real photo later replaces the placeholder
through the normal edit screens.

    python manage.py placeholder_photos
"""
import io
import re
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand
from PIL import Image, ImageDraw, ImageFont

from results.models import StaffRecord, Student, Teacher, User

SIZE = 512

PALETTES = {
    "user": ("#E0F2FE", "#0284C7"),
    "student": ("#DCFCE7", "#16A34A"),
    "teacher": ("#FEF3C7", "#D97706"),
    "staff": ("#E0E7FF", "#4F46E5"),
}

TITLES = {"mr", "mrs", "ms", "miss", "dr", "prof", "sir", "sr"}


def _initials(name):
    words = re.findall(r"[A-Za-z0-9]+", name or "")
    meaningful = [w for w in words if w.lower() not in TITLES] or words
    if not meaningful:
        return "?"
    if len(meaningful) == 1:
        return meaningful[0][:2].upper()
    return (meaningful[0][0] + meaningful[-1][0]).upper()


def _placeholder_image(name, role):
    background, silhouette = PALETTES[role]
    image = Image.new("RGB", (SIZE, SIZE), background)
    draw = ImageDraw.Draw(image)

    # Simple head-and-shoulders figure. It is clearly generic and never
    # pretends to be a photograph of the person.
    draw.ellipse((186, 120, 326, 278), fill=silhouette)
    draw.ellipse((92, 286, 420, 596), fill=silhouette)

    try:
        font = ImageFont.load_default(size=68)
        small = ImageFont.load_default(size=22)
    except TypeError:  # older Pillow without sized default font
        font = ImageFont.load_default()
        small = font

    initials = _initials(name)
    box = draw.textbbox((0, 0), initials, font=font)
    x = (SIZE - (box[2] - box[0])) / 2 - box[0]
    y = 382 - (box[3] - box[1]) / 2 - box[1]
    draw.text((x, y), initials, fill="white", font=font)

    label = "TEMP PHOTO"
    box = draw.textbbox((0, 0), label, font=small)
    x = (SIZE - (box[2] - box[0])) / 2 - box[0]
    draw.text((x, 474), label, fill="white", font=small)
    return image


def _encode(image, suffix):
    fmt = {".png": "PNG", ".webp": "WEBP", ".gif": "GIF"}.get(suffix, "JPEG")
    buffer = io.BytesIO()
    if fmt == "JPEG":
        image.save(buffer, format=fmt, quality=90, optimize=True)
    else:
        image.save(buffer, format=fmt, optimize=True)
    return buffer.getvalue()


class Command(BaseCommand):
    help = "Add temporary placeholders for missing account photos."

    TARGETS = (
        (User, "image", "user", lambda obj: obj.get_full_name() or obj.username),
        (Teacher, "photo", "teacher", lambda obj: obj.full_name),
        (Student, "photo", "student", lambda obj: obj.name),
        (StaffRecord, "photo", "staff", lambda obj: obj.name),
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--media-root", type=str, default="",
            help="Media folder to fill (default: settings.MEDIA_ROOT).",
        )

    def handle(self, *args, **options):
        media_root = (Path(options["media_root"]) if options["media_root"]
                      else Path(settings.MEDIA_ROOT)).resolve()
        created = existing = invalid = 0

        for model, field_name, role, label_for in self.TARGETS:
            rows = (
                model._default_manager
                .exclude(**{field_name: ""})
                .exclude(**{f"{field_name}__isnull": True})
            )
            for obj in rows.iterator():
                field = getattr(obj, field_name)
                raw = (getattr(field, "name", "") or "").strip().replace("\\", "/")
                if not raw:
                    continue
                relative = Path(raw)
                if relative.is_absolute() or ".." in relative.parts:
                    invalid += 1
                    continue
                target = (media_root / relative).resolve()
                try:
                    target.relative_to(media_root)
                except ValueError:
                    invalid += 1
                    continue
                if target.is_file():
                    existing += 1
                    continue

                image = _placeholder_image(label_for(obj), role)
                payload = _encode(image, target.suffix.lower())
                try:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with open(target, "xb") as handle:
                        handle.write(payload)
                except FileExistsError:
                    existing += 1
                    continue
                except OSError as exc:
                    invalid += 1
                    self.stderr.write(f"Could not write {raw}: {exc}")
                    continue
                created += 1
                self.stdout.write(f"Placeholder: {raw}")

        if created:
            self.stdout.write(self.style.SUCCESS(
                f"Added {created} placeholder photo(s); "
                f"kept {existing} existing photo(s)."
            ))
        elif invalid:
            self.stdout.write(self.style.WARNING(
                f"No placeholders added; {invalid} photo path(s) were invalid."
            ))
        else:
            self.stdout.write(self.style.SUCCESS(
                "All account photos are present; no placeholders added."
            ))
