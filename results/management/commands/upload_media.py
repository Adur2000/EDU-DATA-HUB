"""Copy uploads that are only on this machine's disk into the media bucket.

Uploads used to be written to ``MEDIA_ROOT``. Once ``MEDIA_S3_BUCKET`` is set,
new uploads go to the bucket, but the pictures that were saved earlier are
still on the old disk. Run this command once, while that disk is still there,
and those pictures become part of the bucket too.

The command is safe to run again: a file that the bucket already holds is
skipped. It only reads the local disk and writes through the configured
storage, so it works with any bucket and does nothing without one.
"""
from pathlib import Path

from django.apps import apps
from django.conf import settings
from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.management.base import BaseCommand
from django.db import models

FILE_FIELD_TYPES = (models.FileField, models.ImageField)


class Command(BaseCommand):
    help = "Upload pictures and documents on the local disk to the media bucket."

    def add_arguments(self, parser):
        parser.add_argument(
            "--source",
            default=str(settings.MEDIA_ROOT),
            help="Folder that holds the old files (default: MEDIA_ROOT).",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Only count what would be uploaded.",
        )

    def handle(self, *args, **options):
        source_root = Path(options["source"])
        dry_run = options["dry_run"]
        storage = default_storage
        if not settings.MEDIA_STORAGE_BUCKET:
            self.stdout.write(self.style.WARNING(
                "MEDIA_S3_BUCKET is not set, so uploads still live on the disk. "
                "Nothing to copy."))
            return
        self.stdout.write(f"Bucket: {settings.MEDIA_STORAGE_BUCKET}")
        self.stdout.write(f"From:   {source_root}")

        uploaded = skipped = missing = 0
        for model in apps.get_models():
            fields = [field for field in model._meta.get_fields()
                      if isinstance(field, FILE_FIELD_TYPES) and field.concrete]
            if not fields:
                continue
            names = [field.name for field in fields]
            rows = model._default_manager.only("pk", *names).iterator(chunk_size=500)
            for row in rows:
                for field in fields:
                    stored = getattr(row, field.name)
                    name = getattr(stored, "name", "") or ""
                    if not name:
                        continue
                    try:
                        if storage.exists(name):
                            skipped += 1
                            continue
                    except Exception as error:  # a bucket that cannot be read
                        self.stderr.write(f"{name}: {error}")
                        missing += 1
                        continue
                    local = source_root / name
                    if not local.is_file():
                        missing += 1
                        continue
                    if dry_run:
                        uploaded += 1
                        continue
                    with local.open("rb") as handle:
                        saved = storage.save(name, ContentFile(handle.read()))
                    if saved != name:
                        setattr(row, field.name, saved)
                        row.save(update_fields=[field.name])
                    uploaded += 1

        verb = "would upload" if dry_run else "uploaded"
        self.stdout.write(self.style.SUCCESS(
            f"{verb} {uploaded}, skipped {skipped} already in the bucket, "
            f"{missing} not found on this disk."))
