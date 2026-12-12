"""Where uploaded files live: a bucket when one is configured, else the disk.

Every ``FileField`` and ``ImageField`` writes through Django's default
storage. On Railway that default was the container's own disk, and the disk is
erased on every redeploy or restart, so news pictures and profile pictures
went missing. When an S3-compatible bucket is configured (Cloudflare R2, AWS
S3, Backblaze B2, MinIO) the same fields write to the bucket instead and the
files survive.

The settings are read here rather than in ``settings.py`` so they can be
checked with a plain dictionary in the tests.
"""
from __future__ import annotations

from typing import Mapping

#: Words that mean "yes" in an environment variable.
TRUE_WORDS = {"1", "true", "yes", "on"}

#: Folder inside the bucket, so media never mixes with the database backups.
DEFAULT_PREFIX = "media"


def _flag(environ: Mapping[str, str], name: str, default: bool = False) -> bool:
    value = environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in TRUE_WORDS


def _text(environ: Mapping[str, str], name: str, fallback: str = "") -> str:
    value = environ.get(name) or fallback
    return (value or "").strip()


def storage_config(environ: Mapping[str, str]) -> dict | None:
    """Django ``STORAGES['default']`` entry, or ``None`` to keep the disk.

    ``MEDIA_S3_BUCKET`` turns the bucket on. The endpoint, region and keys fall
    back to the ``BACKUP_S3_*`` and ``AWS_*`` names that database backups
    already use, so a school that set those up needs one new variable.
    """
    bucket = _text(environ, "MEDIA_S3_BUCKET") or _text(environ, "AWS_STORAGE_BUCKET_NAME")
    if not bucket:
        return None
    endpoint = _text(environ, "MEDIA_S3_ENDPOINT_URL") or _text(environ, "BACKUP_S3_ENDPOINT_URL")
    region = _text(environ, "MEDIA_S3_REGION") or _text(environ, "BACKUP_S3_REGION")
    if not region and "r2.cloudflarestorage.com" in endpoint:
        region = "auto"
    public = _flag(environ, "MEDIA_S3_PUBLIC", False)
    prefix = _text(environ, "MEDIA_S3_PREFIX", DEFAULT_PREFIX).strip("/")

    options = {
        "bucket_name": bucket,
        # A second upload with the same name must never replace the first.
        "file_overwrite": False,
        "querystring_auth": not public,
        "default_acl": "public-read" if public else None,
        "signature_version": "s3v4",
        "object_parameters": {"CacheControl": "public, max-age=2592000"},
    }
    if prefix:
        options["location"] = prefix
    if endpoint:
        options["endpoint_url"] = endpoint
    if region:
        options["region_name"] = region
    domain = _text(environ, "MEDIA_S3_CUSTOM_DOMAIN")
    if domain:
        options["custom_domain"] = domain
    return {"BACKEND": "storages.backends.s3.S3Storage", "OPTIONS": options}


def bucket_name(environ: Mapping[str, str]) -> str:
    """The configured bucket, or an empty string when media stays on disk."""
    config = storage_config(environ)
    if not config:
        return ""
    return config["OPTIONS"]["bucket_name"]
