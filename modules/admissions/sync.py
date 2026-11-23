"""Automatic pull of Google Form responses from response spreadsheets.

School staff should never have to click "pull" for an answer to appear. Every
connection that has a response spreadsheet is checked on a timer — all forms,
all schools — and each sheet row is filed through the same ingestion path a
live delivery uses. The manual button stays available as an optional extra.

The scheduler runs inside the web process (a daemon thread), so it needs no
cron job, broker or extra worker on the school's deployment. Duplicate pulls
are harmless: row ids are stable, and a row that was already filed is skipped.
"""

import logging
import threading
import time

from django.conf import settings
from django.db import close_old_connections

from . import services
from .models import AdmissionFormConnection

logger = logging.getLogger(__name__)

#: Three minutes, as the school asked. Override with
#: ``ADMISSIONS_SHEET_SYNC_SECONDS`` when a different cadence is wanted.
DEFAULT_INTERVAL_SECONDS = 180
MIN_INTERVAL_SECONDS = 60

#: Paused and disconnected connections are left alone.
SYNCABLE_STATUSES = ("active", "draft", "error")

_run_lock = threading.Lock()
_start_lock = threading.Lock()
_started = False


def interval_seconds():
    """Seconds between pulls, clamped so a typo cannot hammer Google."""
    try:
        value = int(getattr(settings, "ADMISSIONS_SHEET_SYNC_SECONDS",
                            DEFAULT_INTERVAL_SECONDS))
    except (TypeError, ValueError):
        return DEFAULT_INTERVAL_SECONDS
    return max(MIN_INTERVAL_SECONDS, value)


def syncable_connections():
    return (AdmissionFormConnection.objects
            .filter(status__in=SYNCABLE_STATUSES)
            .exclude(spreadsheet_url="")
            .order_by("pk"))


def sync_all_sheets(queryset=None):
    """Pull every connected, link-shared response sheet once.

    Returns ``{"connections", "sent", "skipped", "failed", "errors"}``. One
    broken spreadsheet never stops the others.
    """
    if not _run_lock.acquire(blocking=False):
        return None  # another pull is still running in this process
    summary = {"connections": 0, "sent": 0, "skipped": 0, "failed": 0,
               "errors": []}
    try:
        connections = (queryset if queryset is not None
                       else syncable_connections())
        for connection in connections:
            summary["connections"] += 1
            try:
                result = services.sync_connection_from_sheet(connection)
            except services.IntegrationError as exc:
                summary["failed"] += 1
                summary["errors"].append(f"{connection.name}: {exc}")
                continue
            except Exception as exc:  # pragma: no cover - defensive
                logger.exception("Admissions sheet pull crashed for %s",
                                 connection.pk)
                summary["failed"] += 1
                summary["errors"].append(f"{connection.name}: {exc}")
                continue
            summary["sent"] += result["sent"]
            summary["skipped"] += result["skipped"]
            summary["failed"] += result["failed"]
            summary["errors"].extend(
                f"{connection.name}: {message}" for message in result["errors"])
    finally:
        _run_lock.release()
    return summary


def _run_forever():
    time.sleep(10)  # let the server finish booting before the first pull
    while True:
        close_old_connections()
        try:
            summary = sync_all_sheets()
            if summary and (summary["sent"] or summary["errors"]):
                logger.info(
                    "Admissions sheet pull: %s connection(s), %s filed, "
                    "%s skipped, %s failed.", summary["connections"],
                    summary["sent"], summary["skipped"], summary["failed"])
        except Exception:  # pragma: no cover - the loop must survive
            logger.exception("Automatic admissions sheet pull failed")
        finally:
            close_old_connections()
        time.sleep(interval_seconds())


def start_scheduler():
    """Start the daemon puller once per process. Returns True if it started."""
    global _started
    if not getattr(settings, "ADMISSIONS_AUTO_SYNC_ENABLED", True):
        return False
    with _start_lock:
        if _started:
            return False
        thread = threading.Thread(
            target=_run_forever, name="admissions-sheet-pull", daemon=True)
        thread.start()
        _started = True
    logger.info("Automatic admissions sheet pull started (every %ss).",
                interval_seconds())
    return True
