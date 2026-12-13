"""PostgreSQL dumps, so the off-site backup also covers a real deployment.

``backup_database`` used to know only SQLite: it opened the database file with
``sqlite3``. On Railway the database is PostgreSQL, so that file does not exist
and every backup failed. This module gives the same command a PostgreSQL path:
``pg_dump`` writes one custom-format archive, the archive is uploaded to the
bucket, and the rehearsal restores it into a throwaway database and counts the
same core tables the SQLite rehearsal counts.

The password is passed through the environment, never on the command line, and
every failure names the missing piece (``pg_dump`` not installed, no CREATEDB
right) instead of a bare traceback.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import uuid
from pathlib import Path

from django.conf import settings
from django.core.management.base import CommandError

PG_DUMP = "pg_dump"
PG_RESTORE = "pg_restore"

#: Tables counted after a rehearsal restore, and the name shown to the user.
CORE_TABLES = (
    ("results_user", "users"),
    ("results_school", "schools"),
    ("results_student", "students"),
)


def database_settings():
    return settings.DATABASES["default"]


def is_postgres(database=None):
    database = database or database_settings()
    return "postgres" in (database.get("ENGINE") or "")


def pg_env(database=None):
    """libpq environment for pg_dump / pg_restore / psycopg."""
    database = database or database_settings()
    env = {
        "PGHOST": str(database.get("HOST") or ""),
        "PGPORT": str(database.get("PORT") or ""),
        "PGUSER": str(database.get("USER") or ""),
        "PGPASSWORD": str(database.get("PASSWORD") or ""),
        "PGDATABASE": str(database.get("NAME") or ""),
        "PGCONNECT_TIMEOUT": "15",
    }
    # ``DATABASE_URL`` query parameters arrive in OPTIONS (a unix socket
    # host, an sslmode, a different user), so they must reach libpq too.
    options = database.get("OPTIONS") or {}
    for option, variable in (
        ("host", "PGHOST"),
        ("port", "PGPORT"),
        ("user", "PGUSER"),
        ("password", "PGPASSWORD"),
        ("dbname", "PGDATABASE"),
        ("sslmode", "PGSSLMODE"),
    ):
        if options.get(option):
            env[variable] = str(options[option])
    return {key: value for key, value in env.items() if value}


def _tool(binary):
    path = shutil.which(binary)
    if path:
        return path
    raise CommandError(
        f"{binary} is not installed on this machine, so a PostgreSQL backup "
        f"cannot run. Add the PostgreSQL client tools to the image "
        f"(nixpacks.toml already asks for postgresql-client) and redeploy."
    )


def _run(command, env_extra):
    env = {**os.environ, **env_extra}
    return subprocess.run(
        command, env=env, capture_output=True, text=True, check=False)


def _tail(text, limit=600):
    text = (text or "").strip()
    return text[-limit:]


def dump_database(dest):
    """Write one custom-format archive of the live database to ``dest``."""
    dest = Path(dest)
    if dest.exists():
        dest.unlink()
    command = [
        _tool(PG_DUMP),
        "--format=custom",
        "--no-owner",
        "--no-privileges",
        "--file", str(dest),
    ]
    result = _run(command, pg_env())
    if result.returncode != 0:
        raise CommandError(
            f"pg_dump failed (exit {result.returncode}): {_tail(result.stderr)}")
    if not dest.exists() or dest.stat().st_size == 0:
        raise CommandError(f"pg_dump produced no data in {dest}.")
    return dest


def archive_objects(dump):
    """Names in the archive, used to prove it is readable."""
    result = _run([_tool(PG_RESTORE), "--list", str(dump)], pg_env())
    if result.returncode != 0:
        raise CommandError(
            f"The archive cannot be read: {_tail(result.stderr)}")
    return [
        line for line in (result.stdout or "").splitlines()
        if line and not line.startswith(";")
    ]


def _psycopg():
    try:
        import psycopg
    except ImportError as exc:  # pragma: no cover - psycopg is a requirement
        raise CommandError(
            "psycopg is not installed, so the restore rehearsal cannot create "
            "a temporary database.") from exc
    return psycopg


def _connect(dbname=None):
    psycopg = _psycopg()
    database = database_settings()
    return psycopg.connect(
        host=database.get("HOST") or None,
        port=database.get("PORT") or None,
        user=database.get("USER") or None,
        password=database.get("PASSWORD") or None,
        dbname=dbname or database.get("NAME"),
        connect_timeout=15,
        autocommit=True,
    )


def _counts(database_name):
    counts = {}
    with _connect(database_name) as conn, conn.cursor() as cursor:
        for table, label in CORE_TABLES:
            try:
                cursor.execute(f'SELECT COUNT(*) FROM "{table}"')
                counts[label] = cursor.fetchone()[0]
            except Exception:  # noqa: BLE001 — a missing table is "n/a"
                counts[label] = "n/a"
    return counts


def restore_drill(dump):
    """Restore the archive into a throwaway database and count core tables.

    The live database is never touched. Without the CREATEDB right the
    rehearsal falls back to reading the archive, so the command still proves
    the file is intact and says what is missing for the full drill.
    """
    objects = archive_objects(dump)
    if not objects:
        raise CommandError("The archive is empty; nothing to restore.")

    temp_name = f"edudata_drill_{uuid.uuid4().hex[:8]}"
    try:
        with _connect() as conn:
            conn.execute(f'CREATE DATABASE "{temp_name}"')
    except Exception as exc:  # noqa: BLE001 — reported, then archive-only
        return {
            "mode": "archive-only",
            "objects": len(objects),
            "detail": (
                f"Could not create a temporary database ({exc}). The archive "
                f"is readable. To rehearse the full restore, give the database "
                f"user the CREATEDB right: ALTER ROLE <user> CREATEDB;"
            ),
            "counts": {},
        }

    try:
        result = _run(
            [
                _tool(PG_RESTORE), "--no-owner", "--no-privileges",
                "--dbname", temp_name, str(dump),
            ],
            {**pg_env(), "PGDATABASE": temp_name},
        )
        counts = _counts(temp_name)
    finally:
        try:
            with _connect() as conn:
                conn.execute(f'DROP DATABASE IF EXISTS "{temp_name}"')
        except Exception:  # noqa: BLE001 — a leftover drill db is harmless
            pass

    if result.returncode != 0:
        raise CommandError(
            f"The rehearsal restore failed (exit {result.returncode}): "
            f"{_tail(result.stderr)}")
    return {"mode": "restored", "objects": len(objects),
            "detail": "", "counts": counts}


def restore_live(dump):
    """Restore an archive over the live database (confirmed by the caller).

    ``--clean --if-exists`` replaces the current objects. The caller makes a
    safety backup first; this function only runs the restore.
    """
    # pg_restore refuses to write to a database it was not told about, and
    # PGDATABASE alone is not enough, so the name is passed explicitly.
    database_name = str(database_settings().get("NAME") or "")
    result = _run(
        [
            _tool(PG_RESTORE), "--clean", "--if-exists", "--no-owner",
            "--no-privileges", "--dbname", database_name, str(dump),
        ],
        pg_env(),
    )
    if result.returncode != 0:
        raise CommandError(
            f"pg_restore failed (exit {result.returncode}): "
            f"{_tail(result.stderr)}")
    return True
