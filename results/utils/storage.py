"""Helpers for working with file fields across local and remote (S3/R2) storage.

When media is on Cloudflare R2, ``FieldFile.path`` raises NotImplementedError
because there is no local filesystem.  These helpers download the file to a
temporary location on disk so libraries that require a real file path
(xhtml2pdf, openpyxl XLImage, reportlab) can still read it.
"""
import os
import tempfile
from contextlib import contextmanager

from django.conf import settings


def is_remote_storage() -> bool:
    """True when the default storage backend is an S3/R2 backend."""
    backend = settings.STORAGES["default"]["BACKEND"]
    return "S3Storage" in backend or "s3" in backend.lower()


@contextmanager
def resolve_local_path(field_file):
    """Yield a filesystem path for a Django FileField/ImageField.

    For local storage this is just ``field_file.path``.  For remote storage
    (R2/S3) the file is downloaded to a NamedTemporaryFile and cleaned up
    after the context exits.
    """
    if not field_file:
        yield None
        return

    if not is_remote_storage():
        yield field_file.path
        return

    suffix = os.path.splitext(field_file.name or "")[1] or ""
    tmp = tempfile.NamedTemporaryFile(suffix=suffix, delete=False)
    try:
        for chunk in field_file.chunks():
            tmp.write(chunk)
        tmp.close()
        yield tmp.name
    finally:
        try:
            os.unlink(tmp.name)
        except OSError:
            pass


def media_url_to_local_path(uri: str):
    """Resolve a /media/... URL to a local file path.

    Used by xhtml2pdf ``link_callback``.  For local storage this maps
    directly to MEDIA_ROOT.  For remote storage the file is downloaded
    to a temp file (caller is responsible for cleanup — xhtml2pdf reads
    it during PDF generation and the temp dir is cleared by the OS).
    """
    if not uri or not uri.startswith(settings.MEDIA_URL):
        return uri

    from django.core.files.storage import default_storage

    key = uri[len(settings.MEDIA_URL):]

    if not is_remote_storage():
        return os.path.join(str(settings.MEDIA_ROOT), key)

    suffix = os.path.splitext(key)[1] or ""
    tmp = tempfile.NamedTemporaryFile(suffix=suffix, delete=False)
    try:
        if default_storage.exists(key):
            with default_storage.open(key) as f:
                for chunk in f.chunks():
                    tmp.write(chunk)
    except Exception:
        pass
    tmp.close()
    return tmp.name
