"""Off-site copies of a verified database backup.

``backup_database`` writes to the container's filesystem, and on Railway that
filesystem is ephemeral: a redeploy takes the only copy of every school's data
with it. When an S3-compatible bucket is configured (Cloudflare R2, AWS S3,
Backblaze B2, MinIO) the verified dump is uploaded as well, and that copy is
the one that survives.

Nothing here is imported at startup, and boto3 is an optional dependency: a
deployment that has not configured a bucket never touches this module.
"""
import logging
from pathlib import Path

from django.conf import settings

logger = logging.getLogger(__name__)


def object_store_config():
    return {
        "bucket": getattr(settings, "BACKUP_S3_BUCKET", "") or "",
        "prefix": (getattr(settings, "BACKUP_S3_PREFIX", "db") or "").strip("/"),
        "endpoint_url": getattr(settings, "BACKUP_S3_ENDPOINT_URL", "") or "",
        "region": getattr(settings, "BACKUP_S3_REGION", "") or "",
    }


def upload_enabled():
    """True when an off-site bucket is configured."""
    return bool(object_store_config()["bucket"])


def object_key(path):
    config = object_store_config()
    name = Path(path).name
    return f"{config['prefix']}/{name}" if config["prefix"] else name


def s3_client():
    """Build one S3 client from the backup settings.

    ``boto3`` is an optional dependency, so it is imported here and not at
    startup. Credentials come from the usual ``AWS_*`` environment variables.
    """
    config = object_store_config()
    if not config["bucket"]:
        raise RuntimeError("BACKUP_S3_BUCKET is not configured")
    try:
        import boto3  # imported lazily: optional dependency
    except ImportError as exc:
        raise RuntimeError(
            "Off-site backups are configured but boto3 is not installed "
            "(pip install boto3)."
        ) from exc

    client_kwargs = {}
    if config["endpoint_url"]:
        client_kwargs["endpoint_url"] = config["endpoint_url"]
    if config["region"]:
        client_kwargs["region_name"] = config["region"]
    return boto3.client("s3", **client_kwargs)


def upload_backup(path):
    """Upload one backup file to the configured bucket; return its key.

    Raises on any failure. The caller decides what a failed off-site copy
    means, but it must be loud: this is the copy that outlives the container.
    """
    config = object_store_config()
    path = Path(path)
    if not path.is_file():
        raise RuntimeError(f"Backup file not found: {path}")
    client = s3_client()
    key = object_key(path)
    client.upload_file(str(path), config["bucket"], key)
    logger.info("Backup uploaded to s3://%s/%s", config["bucket"], key)
    return key
