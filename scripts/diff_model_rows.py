"""Row-level diff of one model between SQLite and PostgreSQL snapshots.

Prints the actual field values side by side for a small model so a content
checksum difference can be traced to the exact field (e.g. naive vs aware
datetimes) instead of being guessed.

Usage:
    python scripts/diff_model_rows.py <app.Model>
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import django  # noqa: E402

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "srms.settings")
django.setup()

from django.conf import settings  # noqa: E402
from django.apps import apps  # noqa: E402

REHEARSAL_URL = "postgresql://postgres@127.0.0.1:5433/edudata_rehearsal"

# Register the rehearsal DB as a second read-only alias.
if "rehearsal" not in settings.DATABASES:
    settings.DATABASES["rehearsal"] = {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": "edudata_rehearsal",
        "USER": "postgres",
        "HOST": "127.0.0.1",
        "PORT": "5433",
        "OPTIONS": {},
        "TIME_ZONE": None,
        "CONN_HEALTH_CHECKS": False,
        "ATOMIC_REQUESTS": False,
        "AUTOCOMMIT": True,
        "CONN_MAX_AGE": 0,
        "USER": "postgres",
        "PASSWORD": "",
        "HOST": "127.0.0.1",
        "PORT": "5433",
        "NAME": "edudata_rehearsal",
    }


def fetch(model, using):
    cols = [f.name for f in model._meta.concrete_fields]
    qs = model.objects.using(using).order_by("pk").values_list(*cols)
    return cols, {row[0]: row for row in qs}


def main():
    model = apps.get_model(sys.argv[1])
    cols, live = fetch(model, "default")
    _, pg = fetch(model, "rehearsal")
    for pk in sorted(set(live) & set(pg)):
        a, b = live[pk], pg[pk]
        for name, va, vb in zip(cols, a, b):
            if va != vb:
                print(f"pk={pk} {name}:")
                print(f"  sqlite: {va!r}")
                print(f"  postgres: {vb!r}")


if __name__ == "__main__":
    main()
