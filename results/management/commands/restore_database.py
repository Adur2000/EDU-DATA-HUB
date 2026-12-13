"""Restore the database from a backup (with safety backup first).

SQLite backups are swapped in place; a PostgreSQL ``.dump`` archive is
restored with ``pg_restore --clean``. Both paths make a fresh backup of the
live database first, so a restore can itself be undone.

Usage:
    python manage.py restore_database              # list backups, then prompt
    python manage.py restore_database --list       # list and exit
    python manage.py restore_database --file backups/db-2026-09-23-0200.sqlite3 --yes

Safety: before overwriting the live DB, the current database is first
backed up with the same online-safe method used by backup_database, so a
restore can itself be undone. The replacement is an atomic rename.
"""
import shutil
import sqlite3
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from results.models import BackupLog


class Command(BaseCommand):
    help = "List and restore SQLite database backups."

    def add_arguments(self, parser):
        parser.add_argument("--file", type=str, default="",
                            help="Backup file to restore (relative to BASE_DIR or absolute).")
        parser.add_argument("--list", action="store_true",
                            help="List available backups and exit.")
        parser.add_argument("--yes", action="store_true",
                            help="Skip the interactive confirmation prompt.")

    def handle(self, *args, **options):
        from results import pg_backup

        if pg_backup.is_postgres():
            return self._handle_postgres(options)

        backups_dir = Path(settings.BASE_DIR) / "backups"
        backups = sorted(backups_dir.glob("db-*.sqlite3"), reverse=True)

        if options["list"] or not options["file"]:
            if not backups:
                self.stdout.write("No backups found in backups/.")
                return
            self.stdout.write("Available backups (newest first):")
            for p in backups:
                size = p.stat().st_size
                self.stdout.write(f"  {p.relative_to(settings.BASE_DIR)}  ({size:,} bytes)")
            if options["list"]:
                return
            choice = input("\nFile to restore (blank to cancel): ").strip()
            if not choice:
                self.stdout.write("Restore cancelled.")
                return
            options["file"] = choice

        src = Path(options["file"])
        if not src.is_absolute():
            src = Path(settings.BASE_DIR) / src
        if not src.exists():
            raise CommandError(f"Backup not found: {src}")

        db_path = Path(settings.DATABASES["default"]["NAME"])
        if not options["yes"]:
            answer = input(
                f"\nThis will OVERWRITE {db_path.name} with {src.name}.\n"
                "A safety backup of the current DB is made first.\n"
                "Type RESTORE to continue: "
            ).strip()
            if answer != "RESTORE":
                self.stdout.write("Restore cancelled.")
                return

        # 1. Safety backup of the current (pre-restore) database.
        safety = backups_dir / f"db-pre-restore-{timezone.localtime():%Y-%m-%d-%H%M}.sqlite3"
        try:
            src_conn = sqlite3.connect(str(db_path))
            try:
                tmp_conn = sqlite3.connect(str(safety))
                try:
                    src_conn.backup(tmp_conn)
                    tmp_conn.commit()
                finally:
                    tmp_conn.close()
            finally:
                src_conn.close()
            BackupLog.objects.create(
                filename=str(safety.relative_to(settings.BASE_DIR)),
                size_bytes=safety.stat().st_size,
                status="success",
            )
            self.stdout.write(self.style.SUCCESS(f"Safety backup: {safety.name}"))
        except Exception as exc:  # noqa: BLE001
            BackupLog.objects.create(
                filename=str(safety), status="failed", error_message=str(exc)[:2000],
            )
            raise CommandError(
                f"Safety backup failed — restore aborted ({exc})."
            ) from exc

        # 2. Verify the chosen backup before touching the live DB.
        check = sqlite3.connect(str(src))
        try:
            result = check.execute("PRAGMA integrity_check").fetchone()[0]
        finally:
            check.close()
        if result != "ok":
            raise CommandError(f"Chosen backup failed integrity check: {result}")

        # 3. Atomic swap.
        tmp_live = db_path.with_suffix(".sqlite3.restoring")
        try:
            shutil.copy2(str(src), str(tmp_live))
            shutil.move(str(tmp_live), str(db_path))
        finally:
            if tmp_live.exists():
                tmp_live.unlink(missing_ok=True)

                self.stdout.write(self.style.SUCCESS(
            f"Restored {src.name} -> {db_path.name}. "
            "Restart the application so all connections reopen."
        ))

    def _handle_postgres(self, options):
        """Restore a PostgreSQL ``.dump`` archive over the live database."""
        from results import pg_backup

        backups_dir = Path(settings.BASE_DIR) / "backups"
        backups = sorted(backups_dir.glob("db-*.dump"), reverse=True)

        if options["list"] or not options["file"]:
            if not backups:
                self.stdout.write(
                    "No PostgreSQL backups found in backups/. Run "
                    "backup_database, or copy the archive from the bucket.")
                return
            self.stdout.write("Available backups (newest first):")
            for path in backups:
                self.stdout.write(
                    f"  {path.relative_to(settings.BASE_DIR)}  "
                    f"({path.stat().st_size:,} bytes)")
            if options["list"]:
                return
            choice = input("\nFile to restore (blank to cancel): ").strip()
            if not choice:
                self.stdout.write("Restore cancelled.")
                return
            options["file"] = choice

        src = Path(options["file"])
        if not src.is_absolute():
            src = Path(settings.BASE_DIR) / src
        if not src.exists():
            raise CommandError(f"Backup not found: {src}")

        if not options["yes"]:
            answer = input(
                f"\nThis will REPLACE the live PostgreSQL data with "
                f"{src.name}.\nA safety backup is made first.\n"
                "Type RESTORE to continue: "
            ).strip()
            if answer != "RESTORE":
                self.stdout.write("Restore cancelled.")
                return

        # 1. Safety backup of the live database before anything is replaced.
        safety = backups_dir / (
            f"db-pre-restore-{timezone.localtime():%Y-%m-%d-%H%M}.dump")
        backups_dir.mkdir(parents=True, exist_ok=True)
        try:
            pg_backup.dump_database(safety)
            BackupLog.objects.create(
                filename=self._display_name(safety),
                size_bytes=safety.stat().st_size,
                status="success",
            )
            self.stdout.write(self.style.SUCCESS(
                f"Safety backup: {safety.name}"))
        except Exception as exc:  # noqa: BLE001
            BackupLog.objects.create(
                filename=str(safety), status="failed",
                error_message=str(exc)[:2000],
            )
            raise CommandError(
                f"Safety backup failed — restore aborted ({exc}).") from exc

        # 2. Prove the chosen archive is readable before replacing anything.
        objects = pg_backup.archive_objects(src)
        if not objects:
            raise CommandError(f"{src.name} is empty; restore aborted.")

        # 3. Restore over the live database.
        pg_backup.restore_live(src)
        self.stdout.write(self.style.SUCCESS(
            f"Restored {src.name} ({len(objects)} objects) into the live "
            "database. Restart the application so all connections reopen."
        ))

    @staticmethod
    def _display_name(path: Path) -> str:
        try:
            return str(path.relative_to(settings.BASE_DIR))
        except ValueError:
            return str(path)
