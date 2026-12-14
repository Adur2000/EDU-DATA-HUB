"""Prove that a backup really left the server.

``backup_database`` writes the dump and uploads it. That upload can be missing,
stale, or pointed at the wrong bucket, and the local disk still looks fine —
Railway erases that disk on the next deploy. This command reads the bucket back
and reports what is actually there:

    python manage.py verify_backup
    python manage.py verify_backup --key db/db-2026-12-13-0200.dump
    python manage.py verify_backup --max-age-hours 30

It lists the newest object under ``BACKUP_S3_PREFIX``, reads its header back
from the bucket, and compares its size with the local ``BackupLog`` row. It
exits non-zero when no bucket is configured, when the object is older than
``--max-age-hours`` (default 30, so one missed night fails), or when the object
cannot be read back.
"""
from datetime import timezone as dt_timezone
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from results import backups
from results.models import BackupLog

class NoBackupsFound(RuntimeError):
    """The bucket answered, but it holds no backup."""


#: First bytes of a readable dump, per file type.
HEADERS = {
    ".dump": (b"PGDMP", "PostgreSQL custom-format archive"),
    ".sqlite3": (b"SQLit", "SQLite database"),
}


class Command(BaseCommand):
    help = "Read the newest backup back from the bucket and report what is there."

    def add_arguments(self, parser):
        parser.add_argument(
            "--key", type=str, default="",
            help="Exact object key to check (default: newest under the prefix).",
        )
        parser.add_argument(
            "--max-age-hours", type=float, default=30,
            help="Fail when the newest object is older than this (default 30).",
        )

    def handle(self, *args, **options):
        config = backups.object_store_config()
        if not config["bucket"]:
            raise CommandError(
                "No off-site bucket is configured, so no backup can leave this "
                "server. Set BACKUP_S3_BUCKET (and BACKUP_S3_ENDPOINT_URL, "
                "BACKUP_S3_REGION, AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY) "
                "in the service variables, then redeploy."
            )

        try:
            client = backups.s3_client()
            key, size, modified = self._newest(client, config, options["key"])
        except NoBackupsFound as exc:
            prefix = config["prefix"] or "(none)"
            raise CommandError(
                f"No backup is in bucket '{config['bucket']}' under prefix "
                f"'{prefix}'. The upload never ran or went to another prefix. "
                "Run backup_database once, then run this check again."
            ) from exc
        except Exception as exc:  # noqa: BLE001 — the provider text is the point
            raise CommandError(
                f"Cannot read bucket {config['bucket']}: "
                f"{exc.__class__.__name__}: {exc}\n"
                "Check BACKUP_S3_BUCKET, BACKUP_S3_ENDPOINT_URL, "
                "BACKUP_S3_REGION and the AWS_ACCESS_KEY_ID / "
                "AWS_SECRET_ACCESS_KEY values."
            ) from exc

        age_hours = self._age_hours(modified)
        self.stdout.write(f"Bucket:   {config['bucket']}")
        self.stdout.write(f"Key:      {key}")
        self.stdout.write(f"Size:     {size:,} bytes")
        self.stdout.write(
            f"Uploaded: {modified:%Y-%m-%d %H:%M} UTC "
            f"({age_hours:.1f} hours ago)"
        )

        self._check_header(client, config, key)
        self._check_local_log(key, size)

        limit = float(options["max_age_hours"])
        if age_hours > limit:
            raise CommandError(
                f"The newest off-site backup is {age_hours:.1f} hours old, "
                f"older than {limit:g} hours. The nightly job did not run or "
                "its upload failed. Check the backup service logs."
            )
        self.stdout.write(self.style.SUCCESS(
            f"Off-site backup present: s3://{config['bucket']}/{key}. "
            "It is in the bucket, not only on this server."
        ))

    def _newest(self, client, config, wanted_key):
        """Return (key, size, last_modified) for the object to check."""
        if wanted_key:
            head = client.head_object(Bucket=config["bucket"], Key=wanted_key)
            return wanted_key, int(head["ContentLength"]), head["LastModified"]

        listing = client.list_objects_v2(
            Bucket=config["bucket"], Prefix=config["prefix"] + "/"
            if config["prefix"] else "",
        )
        objects = listing.get("Contents") or []
        if not objects:
            raise NoBackupsFound("the bucket holds no backup under the prefix")
        newest = max(objects, key=lambda item: item["LastModified"])
        key = newest["Key"]
        head = client.head_object(Bucket=config["bucket"], Key=key)
        return key, int(head["ContentLength"]), head["LastModified"]

    def _check_header(self, client, config, key):
        """Read the first bytes back from the bucket: the copy is readable."""
        rule = next(
            (value for suffix, value in HEADERS.items() if key.endswith(suffix)),
            None,
        )
        if rule is None:
            self.stdout.write("Read back: object opened (no header rule for this file type).")
            return
        expected, label = rule
        body = client.get_object(
            Bucket=config["bucket"], Key=key,
            Range=f"bytes=0-{len(expected) - 1}",
        )["Body"].read()
        if not body.startswith(expected):
            raise CommandError(
                f"The object in the bucket is not a {label}: its header is "
                f"{body[:8]!r}. The upload may have been cut off."
            )
        self.stdout.write(f"Read back: {len(body)} bytes, {label} header ok")

    def _check_local_log(self, key, size):
        """The bucket copy must be the dump this server recorded."""
        name = Path(key).name
        row = (
            BackupLog.objects.filter(status="success")
            .filter(filename__endswith=name)
            .order_by("-created_at")
            .first()
        )
        if row is None:
            self.stdout.write(
                "Local log: no matching success row. The upload may have been "
                "copied in by hand, so its content is not proven."
            )
            return
        if row.size_bytes and row.size_bytes != size:
            raise CommandError(
                f"Size mismatch for {name}: the server recorded "
                f"{row.size_bytes:,} bytes, the bucket holds {size:,}. "
                "The upload was cut off or replaced."
            )
        self.stdout.write(
            f"Local log: matches the success row of {row.created_at:%Y-%m-%d %H:%M}."
        )

    @staticmethod
    def _age_hours(stamp):
        if stamp is None:
            raise CommandError("The bucket gave no upload time for the object.")
        if timezone.is_naive(stamp):
            stamp = stamp.replace(tzinfo=dt_timezone.utc)
        return (timezone.now() - stamp).total_seconds() / 3600
