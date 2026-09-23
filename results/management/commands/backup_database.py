"""Backup the SQLite database safely (online, via sqlite3's backup API).

Usage:
    python manage.py backup_database            # normal daily backup
    python manage.py backup_database --keep 30  # override daily retention

Creates backups/db-YYYY-MM-DD-HHMM.sqlite3 using sqlite3.Connection.backup
(a consistent online copy — safe to run while the app is live; never a raw
file copy). Retention keeps the newest ``--keep`` daily backups and 12
weekly backups (the oldest backup within each ISO week). Every attempt is
recorded in results.BackupLog.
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

    def handle(self, *args, **options):
        keep = max(1, options["keep"])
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
                filename=str(dest.relative_to(settings.BASE_DIR)),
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

        removed = self._apply_retention(dest_dir, keep)
        if removed:
            self.stdout.write(f"Retention: removed {removed} old backup(s).")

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
    def _apply_retention(dest_dir: Path, daily_keep: int) -> int:
        """Keep newest N daily + oldest-per-week for 12 weeks."""
        backups = sorted(dest_dir.glob("db-*.sqlite3"))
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
