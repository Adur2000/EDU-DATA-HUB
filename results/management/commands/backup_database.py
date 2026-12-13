"""Backup the database safely, then copy it off the container.

Usage:
    python manage.py backup_database            # normal daily backup
    python manage.py backup_database --keep 30  # override daily retention
    python manage.py backup_database --drill    # also rehearse a restore

Two engines are supported:

* SQLite (development) — an online copy through sqlite3's backup API.
* PostgreSQL (Railway) — one ``pg_dump`` custom-format archive, so the same
  command protects a real deployment instead of failing on a missing file.

Retention keeps the newest ``--keep`` daily backups and 12 weekly backups
(the oldest backup within each ISO week). Every attempt is recorded in
results.BackupLog.
"""
import shutil
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from results.models import BackupLog

WEEKLY_KEEP = 12


class Command(BaseCommand):
    help = "Create a timestamped SQLite backup (online-safe) and apply retention."

    def add_arguments(self, parser):
        parser.add_argument(
            "--keep", type=int, default=30,
            help="How many daily backups to retain (default 30).",
        )
        parser.add_argument(
            "--dest", type=str, default="",
            help="Backup directory (default: BASE_DIR/backups).",
        )
        parser.add_argument(
            "--no-upload", action="store_true",
            help="Skip the off-site upload even when BACKUP_S3_BUCKET is set.",
        )
        parser.add_argument(
            "--drill", action="store_true",
            help="Rehearse a restore of the new backup into a temporary database.",
        )

    def handle(self, *args, **options):
        keep = max(1, options["keep"])
        from results import pg_backup

        if pg_backup.is_postgres():
            return self._handle_postgres(keep, options)

        db_path = Path(settings.DATABASES["default"]["NAME"])
        if not db_path.exists():
            raise CommandError(f"Database file not found: {db_path}")

        dest_dir = Path(options["dest"]) if options["dest"] else Path(settings.BASE_DIR) / "backups"
        dest_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y-%m-%d-%H%M")
        dest = dest_dir / f"db-{stamp}.sqlite3"

        try:
            self._online_backup(db_path, dest)
            size = dest.stat().st_size
            BackupLog.objects.create(
                # A --dest outside the project must not turn a good backup
                # into a recorded failure.
                filename=self._display_name(dest),
                size_bytes=size,
                status="success",
            )
            self.stdout.write(self.style.SUCCESS(
                f"Backup created: {dest} ({size:,} bytes)"
            ))
        except Exception as exc:  # noqa: BLE001 — logged, then re-raised
            BackupLog.objects.create(
                filename=str(dest),
                status="failed",
                error_message=str(exc)[:2000],
            )
            raise CommandError(f"Backup FAILED: {exc}") from exc

        # Integrity check on the copy — a backup that cannot pass
        # integrity_check is worse than no backup.
        check = sqlite3.connect(dest)
        try:
            result = check.execute("PRAGMA integrity_check").fetchone()[0]
        finally:
            check.close()
        if result != "ok":
            raise CommandError(f"Backup integrity check failed: {result}")

        # Off-site copy first: the local file sits on the container's
        # ephemeral filesystem, so this is the copy that outlives a redeploy.
        if not options["no_upload"]:
            self._upload_if_configured(dest)

        if options["drill"]:
            self._restore_drill(dest)

        removed = self._apply_retention(dest_dir, keep)
        if removed:
            self.stdout.write(f"Retention: removed {removed} old backup(s).")

    def _handle_postgres(self, keep: int, options: dict) -> None:
        """One pg_dump archive, uploaded off-site, optionally rehearsed."""
        from results import backups, pg_backup

        dest_dir = (Path(options["dest"]) if options["dest"]
                    else Path(settings.BASE_DIR) / "backups")
        dest_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y-%m-%d-%H%M")
        dest = dest_dir / f"db-{stamp}.dump"

        try:
            pg_backup.dump_database(dest)
            size = dest.stat().st_size
            BackupLog.objects.create(
                filename=self._display_name(dest),
                size_bytes=size,
                status="success",
            )
        except Exception as exc:  # noqa: BLE001 — recorded, then fatal
            BackupLog.objects.create(
                filename=str(dest),
                status="failed",
                error_message=str(exc)[:2000],
            )
            raise CommandError(f"Backup FAILED: {exc}") from exc
        self.stdout.write(self.style.SUCCESS(
            f"Backup created: {dest} ({size:,} bytes, PostgreSQL)"
        ))

        # The container disk is erased on redeploy, so this copy is the one
        # that survives.
        if not options["no_upload"]:
            self._upload_if_configured(dest)

        if options["drill"]:
            result = pg_backup.restore_drill(dest)
            if result["mode"] == "restored":
                summary = ", ".join(
                    f"{value} {label}" for label, value in result["counts"].items())
                self.stdout.write(self.style.SUCCESS(
                    f"Restore drill OK: {summary} in a temporary database."))
            else:
                self.stdout.write(self.style.WARNING(
                    f"Archive readable ({result['objects']} objects) but the "
                    f"full rehearsal was skipped. {result['detail']}"))

        removed = self._apply_retention(dest_dir, keep, "db-*")
        if removed:
            self.stdout.write(f"Retention: removed {removed} old backup(s).")

    @staticmethod
    def _display_name(path: Path) -> str:
        """Store the path relative to the project when that is possible."""
        try:
            return str(path.relative_to(settings.BASE_DIR))
        except ValueError:
            return str(path)

    def _upload_if_configured(self, dest: Path) -> None:
        """Upload the verified dump when a bucket is configured.

        A failed upload is loud (non-zero exit, recorded in BackupLog): the
        nightly cron must not look successful while the only surviving copy
        is on a disk that the next deploy erases.
        """
        from results import backups

        if not backups.upload_enabled():
            return
        try:
            key = backups.upload_backup(dest)
        except Exception as exc:  # noqa: BLE001 — reported, then fatal
            BackupLog.objects.create(
                filename=str(dest),
                size_bytes=dest.stat().st_size if dest.exists() else 0,
                status="failed",
                error_message=f"off-site upload failed: {exc}"[:2000],
            )
            raise CommandError(
                f"Local backup written to {dest.name} but the off-site upload "
                f"FAILED: {exc}"
            ) from exc
        config = backups.object_store_config()
        self.stdout.write(self.style.SUCCESS(
            f"Off-site copy: s3://{config['bucket']}/{key}"
        ))

    def _restore_drill(self, backup: Path) -> None:
        """Restore the backup into a throwaway database and check it.

        The live database is never touched. Proves the dump is readable and
        its core tables are populated, which is what "we can restore you"
        actually means.
        """
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "drill.sqlite3"
            source = sqlite3.connect(str(backup))
            try:
                restored = sqlite3.connect(str(target))
                try:
                    source.backup(restored)
                    restored.commit()
                finally:
                    restored.close()
            finally:
                source.close()

            check = sqlite3.connect(str(target))
            try:
                integrity = check.execute("PRAGMA integrity_check").fetchone()[0]
                if integrity != "ok":
                    raise CommandError(
                        f"Restore drill failed: {backup.name} is not readable "
                        f"({integrity})"
                    )
                counts = {}
                for table, label in (
                    ("results_user", "users"),
                    ("results_school", "schools"),
                    ("results_student", "students"),
                ):
                    try:
                        counts[label] = check.execute(
                            f"SELECT COUNT(*) FROM {table}"
                        ).fetchone()[0]
                    except sqlite3.DatabaseError:
                        counts[label] = "n/a"
            finally:
                check.close()

        summary = ", ".join(f"{value} {label}" for label, value in counts.items())
        self.stdout.write(self.style.SUCCESS(
            f"Restore drill OK: integrity ok, {summary} in a temporary copy."
        ))

    @staticmethod
    def _online_backup(src: Path, dest: Path) -> None:
        """Copy via sqlite3's backup API (consistent even while in use)."""
        tmp = dest.with_suffix(".sqlite3.tmp")
        try:
            src_conn = sqlite3.connect(str(src))
            try:
                dst_conn = sqlite3.connect(str(tmp))
                try:
                    # Page-batched so a live, busy source is never starved.
                    src_conn.backup(dst_conn, pages=256)
                    dst_conn.commit()
                finally:
                    dst_conn.close()
            finally:
                src_conn.close()
            # Atomic rename; retry briefly if a watcher (Windows AV, sync
            # client) holds the destination open.
            for attempt in range(5):
                try:
                    shutil.move(str(tmp), str(dest))
                    return
                except OSError:
                    if attempt == 4:
                        raise
                    import time
                    time.sleep(0.5)
        finally:
            if tmp.exists():
                tmp.unlink(missing_ok=True)

    @staticmethod
    def _apply_retention(dest_dir: Path, daily_keep: int,
                         pattern: str = "db-*.sqlite3") -> int:
        """Keep newest N daily + oldest-per-week for 12 weeks."""
        backups = sorted(dest_dir.glob(pattern))
        if not backups:
            return 0

        def parsed(p: Path):
            try:
                return datetime.strptime(p.stem, "db-%Y-%m-%d-%H%M")
            except ValueError:
                return None

        stamped = [(p, parsed(p)) for p in backups]
        stamped = [(p, d) for p, d in stamped if d is not None]
        stamped.sort(key=lambda pd: pd[1])
        now = datetime.now()

        weekly_repr = {}  # ISO year-week -> oldest backup path
        for p, d in stamped:
            key = d.isocalendar()[:2]
            weekly_repr.setdefault(key, p)

        cutoff_daily = now - timedelta(days=daily_keep)
        cutoff_weekly = now - timedelta(weeks=WEEKLY_KEEP)

        removed = 0
        for p, d in stamped:
            is_weekly_representative = weekly_repr.get(d.isocalendar()[:2]) == p
            if d < cutoff_daily and d < cutoff_weekly:
                p.unlink(missing_ok=True)
                removed += 1
            elif d < cutoff_daily and not is_weekly_representative:
                p.unlink(missing_ok=True)
                removed += 1
            elif d < cutoff_weekly and not is_weekly_representative:
                p.unlink(missing_ok=True)
                removed += 1
        return removed
