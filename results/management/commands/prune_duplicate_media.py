"""Report and remove duplicated uploads under MEDIA_ROOT.

Re-saving the same picture (or uploading it twice) leaves suffixed copies
next to the original ("re.jpg" and "re_29zlTEN.jpg", "Picture1.png" and
"Picture1_6wRC9nr.png"). They cost storage and make it hard to tell which
file a record actually uses.

Only byte-identical files are considered duplicates, and a copy is deleted
only when no model field references it. Dry run by default.

    manage.py prune_duplicate_media            # report
    manage.py prune_duplicate_media --apply    # delete unreferenced copies
"""
import hashlib
import os

from django.apps import apps
from django.conf import settings
from django.core.management.base import BaseCommand


def _file_fields():
    for model in apps.get_models():
        for field in model._meta.get_fields():
            if field.get_internal_type() in ("FileField", "ImageField"):
                yield model, field


def _referenced_paths():
    """Every stored path from every file/image field, normalised."""
    referenced = set()
    for model, field in _file_fields():
        try:
            values = (
                model._default_manager
                .exclude(**{f"{field.name}": ""})
                .exclude(**{f"{field.name}__isnull": True})
                .values_list(field.name, flat=True)
            )
        except Exception:
            continue
        for value in values.iterator():
            if value:
                referenced.add(str(value).replace("\\", "/").lstrip("/"))
    return referenced


def _hash(path, chunk=1 << 20):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            block = handle.read(chunk)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


class Command(BaseCommand):
    help = "Report (and with --apply, delete) byte-identical, unreferenced media copies."

    def add_arguments(self, parser):
        parser.add_argument(
            "--apply", action="store_true",
            help="Actually delete the unreferenced duplicate copies.",
        )

    def handle(self, *args, **options):
        apply = options["apply"]
        media_root = str(settings.MEDIA_ROOT)
        if not os.path.isdir(media_root):
            self.stdout.write("No MEDIA_ROOT directory; nothing to do.")
            return

        referenced = _referenced_paths()
        by_hash = {}
        for root, _dirs, files in os.walk(media_root):
            for name in files:
                path = os.path.join(root, name)
                rel = os.path.relpath(path, media_root).replace("\\", "/")
                if rel.startswith(".avatar_cache"):
                    continue
                try:
                    key = (os.path.getsize(path), _hash(path))
                except OSError:
                    continue
                by_hash.setdefault(key, []).append(rel)

        removed = 0
        for (size, _digest), paths in sorted(by_hash.items()):
            if len(paths) < 2:
                continue
            paths.sort(key=lambda p: (len(p), p))
            keeper = next((p for p in paths if p in referenced), paths[0])
            for rel in paths:
                if rel == keeper:
                    continue
                if rel in referenced:
                    self.stdout.write(
                        f"keep {rel}: identical to {keeper} but still referenced"
                    )
                    continue
                self.stdout.write(f"duplicate: {rel} == {keeper} ({size} bytes)")
                if apply:
                    try:
                        os.remove(os.path.join(media_root, rel))
                        removed += 1
                        self.stdout.write(self.style.SUCCESS(f"  deleted {rel}"))
                    except OSError as exc:
                        self.stdout.write(self.style.ERROR(f"  could not delete: {exc}"))

        if not apply:
            self.stdout.write(self.style.WARNING(
                "Report only. Re-run with --apply to delete the copies above."
            ))
        else:
            self.stdout.write(self.style.SUCCESS(f"Deleted {removed} duplicate file(s)."))
