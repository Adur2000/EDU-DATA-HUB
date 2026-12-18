"""Recover the live database and uploaded media if the workspace lost them.

The workspace copies of ``db.sqlite3`` and ``media/`` are not in git (the
repository is public). If the workspace is recreated, Django would otherwise
create an empty database and the site would start with no accounts and no
pictures. This command runs before the preview server starts and:

1. If the database is missing or has 0 users, it restores the newest valid
   backup in ``backups/`` that has users in it.
2. Any uploaded media file that is missing from ``media/`` is restored from
   the newest ``media-*.tar.gz`` archive that contains it.

It never overwrites a database that has users or a media file that exists.
Run it by hand with ``python manage.py ensure_live_data``.
"""
import os
import shutil
import sqlite3
import tarfile
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Restore a missing/empty database and missing media files from backups."

    def add_arguments(self, parser):
        parser.add_argument(
            "--db-path", type=str, default="",
            help="Database file to check (default: the configured SQLite database).",
        )
        parser.add_argument(
            "--media-root", type=str, default="",
            help="Media folder to check (default: settings.MEDIA_ROOT).",
        )
        parser.add_argument(
            "--backups-dir", type=str, default="",
            help="Backup directory (default: BASE_DIR/backups).",
        )
        parser.add_argument(
            "--skip-db", action="store_true", help="Do not check the database.",
        )
        parser.add_argument(
            "--skip-media", action="store_true", help="Do not check media files.",
        )

    def handle(self, *args, **options):
        backups_dir = (Path(options["backups_dir"]) if options["backups_dir"]
                       else Path(settings.BASE_DIR) / "backups")

        if not options["skip_db"]:
            if settings.DATABASES["default"]["ENGINE"] != "django.db.backends.sqlite3":
                self.stdout.write(
                    "Database is not SQLite; automatic recovery is skipped."
                )
            else:
                db_path = (Path(options["db_path"]) if options["db_path"]
                           else Path(settings.DATABASES["default"]["NAME"]))
                self._ensure_database(db_path, backups_dir)

        if not options["skip_media"]:
            media_root = (Path(options["media_root"]) if options["media_root"]
                          else Path(settings.MEDIA_ROOT))
            self._restore_missing_media(media_root, backups_dir)

    @staticmethod
    def _user_count(path):
        """Number of users in a SQLite file; 0 if missing or unreadable."""
        if not path.is_file():
            return 0
        try:
            conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
            try:
                return conn.execute(
                    "SELECT COUNT(*) FROM results_user"
                ).fetchone()[0]
            finally:
                conn.close()
        except sqlite3.Error:
            return 0

    @staticmethod
    def _is_valid(path):
        try:
            conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
            try:
                result = conn.execute("PRAGMA integrity_check").fetchone()[0]
                return result == "ok"
            finally:
                conn.close()
        except sqlite3.Error:
            return False

    def _ensure_database(self, db_path, backups_dir):
        current = self._user_count(db_path)
        if current > 0:
            return False

        candidates = sorted(backups_dir.glob("db-*.sqlite3"), reverse=True)
        for src in candidates:
            if src.resolve() == db_path.resolve():
                continue
            if not self._is_valid(src):
                continue
            users = self._user_count(src)
            if users <= 0:
                continue

            tmp = db_path.with_suffix(".sqlite3.recovering")
            try:
                shutil.copy2(src, tmp)
                # Remove stale SQLite journals so the old empty DB cannot
                # roll back the restored file.
                for suffix in ("-wal", "-shm"):
                    Path(str(db_path) + suffix).unlink(missing_ok=True)
                os.replace(tmp, db_path)
            finally:
                if tmp.exists():
                    tmp.unlink(missing_ok=True)

            self.stdout.write(self.style.SUCCESS(
                f"Database was missing or empty: restored {src.name} "
                f"({users} user(s))."
            ))
            return True

        if current == 0:
            self.stdout.write(self.style.WARNING(
                "Database has no users and no good backup was found in "
                f"{backups_dir}. Check that the production database or a "
                "backup bucket is configured before serving live data."
            ))
        return False

    def _restore_missing_media(self, media_root, backups_dir):
        archives = sorted(backups_dir.glob("media-*.tar.gz"), reverse=True)
        if not archives:
            return 0

        project_root = media_root.parent
        restored = 0
        for archive in archives:
            try:
                tar = tarfile.open(archive, "r:gz")
            except (OSError, tarfile.TarError):
                continue
            try:
                members = tar.getmembers()
                for member in members:
                    if not member.isfile():
                        continue
                    name = member.name.replace("\\", "/")
                    if not name.startswith("media/"):
                        continue
                    parts = Path(name).parts
                    if ".." in parts or name.startswith("/"):
                        continue
                    target = project_root / name
                    try:
                        target.resolve().relative_to(media_root.resolve())
                    except ValueError:
                        continue
                    if target.exists():
                        continue
                    source = tar.extractfile(member)
                    if source is None:
                        continue
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with open(target, "wb") as out:
                        shutil.copyfileobj(source, out)
                    restored += 1
            except (OSError, tarfile.TarError):
                continue
            finally:
                tar.close()

        if restored:
            self.stdout.write(self.style.SUCCESS(
                f"Restored {restored} missing media file(s) from backups/."
            ))
        return restored
