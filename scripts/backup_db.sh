#!/bin/sh
# Daily SQLite backup for EdudataHub — cron entry runs this at 02:00.
#
# Cron example (crontab -e):
#   0 2 * * * cd /path/to/edudatahub && sh ./scripts/backup_db.sh >> backups/backup.log 2>&1
#
# Uses the Django management command (online-safe sqlite3 backup API),
# so it can run while the application is live.
set -eu

cd "$(dirname "$0")/.."

mkdir -p backups

if [ -f .venv/bin/python ]; then
    PY=.venv/bin/python
else
    PY=python3
fi

DJANGO_SETTINGS_MODULE="${DJANGO_SETTINGS_MODULE:-srms.settings}" \
    "$PY" manage.py backup_database --keep 30
