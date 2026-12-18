"""Preserve the live database AND uploaded media files in one step.

The database backup command only copies the database. A restore from that
backup alone still leaves every profile picture, school logo and photo
missing, because uploads live under MEDIA_ROOT and are not part of the dump.
This command runs the normal database backup and then archives the media
folder next to it, with the same timestamp.

Usage:
    python manage.py snapshot_data
    python manage.py snapshot_data --keep 30 --keep-media 30
    python manage.py snapshot_data --no-upload

Files are written to ``backups/`` (git-ignored: it holds real school data and
uploaded pictures and must never be committed to GitHub). When
``BACKUP_S3_BUCKET`` is configured, the media archive is copied to the same
private bucket as the database dump, under ``<prefix>/media/``.

Restore:
    python manage.py restore_database --file backups/db-YYYY-MM-DD-HHMM.sqlite3
    tar -xzf backups/media-YYYY-MM-DD-HHMM.tar.gz -C <project root>
"""
import os
import tarfile
from datetime import datetime
from pathlib import Path

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Back up the database and archive uploaded media files together."

    def add_arguments(self, parser):
        parser.add_argument(
            "--keep", type=int, default=30,
            help="How many daily database backups to retain (default 30).",
        )
        parser.add_argument(
            "--keep-media", type=int, default=30,
            help="How many media archives to retain (default 30).",
        )
        parser.add_argument(
            "--dest", type=str, default="",
            help="Backup directory (default: BASE_DIR/backups).",
        )
        parser.add_argument(
            "--no-upload", action="store_true",
            help="Skip off-site uploads even when BACKUP_S3_BUCKET is set.",
        )

    def handle(self, *args, **options):
        dest_dir = (Path(options["dest"]) if options["dest"]
                    else Path(settings.BASE_DIR) / "backups")
        dest_dir.mkdir(parents=True, exist_ok=True)

        # 1. Database: reuse the verified backup command (online-safe copy,
        #    integrity check, retention and optional off-site upload).
        call_command(
            "backup_database",
            keep=options["keep"],
            dest=str(dest_dir),
            no_upload=options["no_upload"],
        )

        # 2. Uploaded media: one gzipped tar with paths relative to the
        #    project root, so extracting it at the root restores media/.
        archive = self._media_archive(dest_dir)
        if archive is not None:
            size = archive.stat().st_size
            files = self._archive_files
            self.stdout.write(self.style.SUCCESS(
                f"Media snapshot created: {archive} "
                f"({size:,} bytes, {files} file(s))"
            ))

            # 3. Off-site copy, same bucket as the database dump.
            from results import backups

            if not options["no_upload"] and backups.upload_enabled():
                try:
                    config = backups.object_store_config()
                    client = backups.s3_client()
                    prefix = config["prefix"]
                    key = (f"{prefix}/media/{archive.name}" if prefix
                           else f"media/{archive.name}")
                    client.upload_file(str(archive), config["bucket"], key)
                    self.stdout.write(self.style.SUCCESS(
                        f"Off-site media copy: s3://{config['bucket']}/{key}"
                    ))
                except Exception as exc:  # noqa: BLE001 — reported, then fatal
                    raise CommandError(
                        f"Media archive written to {archive} but the off-site "
                        f"upload FAILED: {exc}"
                    ) from exc

        # 4. Retention: keep the newest --keep-media archives.
        keep_media = max(1, options["keep_media"])
        archives = sorted(dest_dir.glob("media-*.tar.gz"), key=lambda p: p.name)
        excess = archives[:-keep_media] if len(archives) > keep_media else []
        for old in excess:
            old.unlink(missing_ok=True)
        if excess:
            self.stdout.write(
                f"Media retention: removed {len(excess)} old archive(s)."
            )

    def _media_archive(self, dest_dir):
        """Write media-YYYY-MM-DD-HHMM.tar.gz and return its path."""
        media_root = Path(settings.MEDIA_ROOT)
        if not media_root.is_dir():
            self.stdout.write(self.style.WARNING(
                f"Media folder not found: {media_root}; no media archive made."
            ))
            return None

        stamp = datetime.now().strftime("%Y-%m-%d-%H%M")
        archive = dest_dir / f"media-{stamp}.tar.gz"
        tmp = archive.with_name(archive.name + ".tmp")
        count = 0
        try:
            with tarfile.open(tmp, "w:gz") as tar:
                for path in sorted(media_root.rglob("*")):
                    if not path.is_file() or path.is_symlink():
                        continue
                    if ".avatar_cache" in path.parts:
                        continue  # derived thumbnails, rebuilt on demand
                    rel = path.relative_to(media_root)
                    tar.add(str(path), arcname=str(Path("media") / rel))
                    count += 1
            os.replace(tmp, archive)
            try:
                archive.chmod(0o600)  # private pictures: owner read/write only
            except OSError:
                pass
        finally:
            if tmp.exists():
                tmp.unlink(missing_ok=True)
        self._archive_files = count
        return archive
