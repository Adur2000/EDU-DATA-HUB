"""Post-load fixup: make nullable FileField values exactly match the source.

Django's XML serializer writes FileField/ImageField NULLs as empty strings,
so after loaddata every empty file field is ''. The live SQLite DB mixes
both conventions (some rows genuinely '', some NULL), so this script reads
the SOURCE values and converges the target DB to them:

    source NULL  -> target NULL
    source ''    -> target ''

Run after loaddata, before the verification snapshot.

Usage:
    FIXUP_ALIAS=rehearsal python scripts/pg_postload_fixup.py
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import django  # noqa: E402

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "srms.settings")
django.setup()

from django.apps import apps  # noqa: E402
from django.conf import settings  # noqa: E402
from django.db import connections  # noqa: E402

CHUNK = 500

# Register the rehearsal target alias (source stays 'default' = SQLite).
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
    target = os.environ.get("FIXUP_ALIAS", "rehearsal")
    src = connections["default"]
    conn = connections[target]
    total = 0
    for model in apps.get_models():
        for field in model._meta.concrete_fields:
            if field.get_internal_type() not in ("FileField", "ImageField"):
                continue
            if not field.null:
                continue
            table = model._meta.db_table
            column = field.column
            pk_col = model._meta.pk.column
            with src.cursor() as c:
                c.execute(
                    f'SELECT "{pk_col}" FROM "{table}" WHERE "{column}" IS NULL'
                )
                null_pks = [r[0] for r in c.fetchall()]
                c.execute(
                    f"SELECT \"{pk_col}\" FROM \"{table}\" "
                    f"WHERE \"{column}\" = %s",
                    [""],
                )
                empty_pks = [r[0] for r in c.fetchall()]
            with conn.cursor() as c:
                for i in range(0, len(null_pks), CHUNK):
                    chunk = null_pks[i:i + CHUNK]
                    placeholders = ",".join(["%s"] * len(chunk))
                    c.execute(
                        f'UPDATE "{table}" SET "{column}" = NULL '
                        f'WHERE "{pk_col}" IN ({placeholders})',
                        chunk,
                    )
                    total += c.rowcount
                for i in range(0, len(empty_pks), CHUNK):
                    chunk = empty_pks[i:i + CHUNK]
                    placeholders = ",".join(["%s"] * len(chunk))
                    c.execute(
                        f'UPDATE "{table}" SET "{column}" = \'\' '
                        f'WHERE "{pk_col}" IN ({placeholders})',
                        chunk,
                    )
                    total += c.rowcount
            if null_pks or empty_pks:
                print(f"{table}.{column}: NULL={len(null_pks)} empty={len(empty_pks)}")
            total += len(null_pks) + len(empty_pks)
    print(f"\nfile-field fixups written: {total}")

    # ---- Phase 2: string convergence -------------------------------------
    # The XML round-trip can trim leading/trailing whitespace in Char/Text
    # values. Source values win: copy any string column value that differs.
    str_types = {
        "CharField", "TextField", "SlugField", "EmailField", "URLField",
        "GenericIPAddressField",
    }
    internal_apps = {"contenttypes", "auth", "admin", "sessions", "django"}
    converged = 0
    for model in apps.get_models():
        if model._meta.app_label in internal_apps:
            continue  # Django-managed tables: never converge (jsonb/lowercase rules)
        for field in model._meta.concrete_fields:
            if field.get_internal_type() not in str_types:
                continue
            table = model._meta.db_table
            column = field.column
            pk_col = model._meta.pk.column
            with src.cursor() as c:
                c.execute(f'SELECT "{pk_col}", "{column}" FROM "{table}"')
                src_map = {r[0]: r[1] for r in c.fetchall()}
            with conn.cursor() as c:
                c.execute(f'SELECT "{pk_col}", "{column}" FROM "{table}"')
                tgt_map = {r[0]: r[1] for r in c.fetchall()}
            diffs = [
                (v, pk) for pk, v in src_map.items()
                if pk in tgt_map and v != tgt_map[pk]
            ]
            if diffs:
                with conn.cursor() as c:
                    c.executemany(
                        f'UPDATE "{table}" SET "{column}" = %s '
                        f'WHERE "{pk_col}" = %s',
                        diffs,
                    )
                converged += len(diffs)
                print(f"{table}.{column}: converged {len(diffs)} value(s)")
    print(f"\nstring convergence updates: {converged}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
