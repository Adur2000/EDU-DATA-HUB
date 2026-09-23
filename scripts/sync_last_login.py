"""Sync last_login from source SQLite to the migrated PostgreSQL DB.

Verification logins (test client, equivalence runs) legitimately update
User.last_login — that is auth metadata written by the act of testing, not
school data drift. This copies the source values onto the migrated DB so a
post-verification snapshot is bit-clean.

Usage:
    FIXUP_ALIAS=rehearsal python scripts/sync_last_login.py
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import django  # noqa: E402

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "srms.settings")
django.setup()

from django.conf import settings  # noqa: E402
from django.db import connections  # noqa: E402

if "rehearsal" not in settings.DATABASES:
    settings.DATABASES["rehearsal"] = {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": "edudata_rehearsal",
        "USER": "postgres",
        "PASSWORD": "",
        "HOST": "127.0.0.1",
        "PORT": "5433",
        "OPTIONS": {},
        "TIME_ZONE": None,
        "CONN_HEALTH_CHECKS": False,
        "ATOMIC_REQUESTS": False,
        "AUTOCOMMIT": True,
        "CONN_MAX_AGE": 0,
    }


def main():
    with connections["default"].cursor() as c:
        c.execute("SELECT id, last_login FROM results_user")
        rows = c.fetchall()
    with connections["rehearsal"].cursor() as c:
        c.executemany(
            "UPDATE results_user SET last_login = %s WHERE id = %s",
            [(ll, i) for i, ll in rows],
        )
    print(f"last_login synced from source for {len(rows)} users")
    return 0


if __name__ == "__main__":
    sys.exit(main())
