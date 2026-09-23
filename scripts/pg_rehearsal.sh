#!/bin/sh
# Phase 1 REHEARSAL: SQLite -> PostgreSQL migration against a throwaway
# PostgreSQL 14 cluster living entirely under /tmp. Nothing here touches the
# live db.sqlite3 (all access to it is read-only via dumpdata) and nothing is
# left running afterwards.
#
# Steps: initdb -> start -> migrate -> dump (SQLite, XML format) -> load (PG)
#        -> source-driven fixups -> snapshot both -> diff -> stop PG.
#
# Proven findings baked into this script:
#   * XML fixtures (not JSON) — Django's JSON serializer truncates datetimes
#     to milliseconds; XML keeps full microsecond precision.
#   * PK-based dump (no --natural-*) — user ids and every FK stay identical.
#   * loaddata fires pre/post_save signals with raw=True; every mutating
#     receiver must no-op on raw or the load crashes / duplicates data.
#   * XML writes FileField NULLs as ''; a source-driven fixup restores the
#     exact NULL/'' mix, and converges whitespace-trimmed strings.
set -eu

cd "$(dirname "$0")/.."
PY=.venv/bin/python
PGROOT=/usr/lib/postgresql/14/bin
PORT=5433
WORK=/tmp/pgrehearsal
DBUSER=pgrehearsal
DBURL="postgresql://postgres@127.0.0.1:$PORT/edudata_rehearsal"

rm -rf "$WORK"
mkdir -p "$WORK/run" "$WORK/log" "$WORK/data"

id "$DBUSER" >/dev/null 2>&1 || useradd -r -s /usr/sbin/nologin "$DBUSER"
chown -R "$DBUSER" "$WORK/data" "$WORK/run" "$WORK/log"

su_run() { su -s /bin/sh "$DBUSER" -c "cd / && $1"; }

cleanup() {
    if [ -f "$WORK/data/PG_VERSION" ]; then
        su -s /bin/sh "$DBUSER" -c "cd / && $PGROOT/pg_ctl -D $WORK/data stop -m immediate" >/dev/null 2>&1 || true
    fi
}
trap cleanup EXIT INT TERM

echo "== 1/8 initdb =="
su_run "$PGROOT/initdb -D $WORK/data -A trust -U postgres" >/dev/null

echo "== 2/8 start throwaway cluster (127.0.0.1:$PORT) =="
su_run "$PGROOT/pg_ctl -D $WORK/data -l $WORK/log/pg.log -o '-p $PORT -k $WORK/run -h 127.0.0.1' start" >/dev/null
for i in $(seq 1 30); do
    $PGROOT/pg_isready -h 127.0.0.1 -p $PORT >/dev/null 2>&1 && break
    sleep 0.5
done
$PGROOT/pg_isready -h 127.0.0.1 -p $PORT
$PGROOT/createdb -h 127.0.0.1 -p $PORT -U postgres edudata_rehearsal

echo "== 3/8 migrate schema on PostgreSQL =="
DATABASE_URL="$DBURL" $PY manage.py migrate --no-input > "$WORK/migrate.log" 2>&1 \
    || { echo "MIGRATE FAILED — full log:"; cat "$WORK/migrate.log"; exit 1; }
tail -1 "$WORK/migrate.log"

echo "== 4/8 dump SQLite -> XML fixture (read-only on live DB) =="
$PY manage.py dumpdata \
    -e contenttypes -e auth.Permission -e sessions -e admin.LogEntry \
    --format xml -o "$WORK/fixture.xml"
echo "   fixture: $(wc -c < "$WORK/fixture.xml") bytes"

echo "== 5/8 load fixture into PostgreSQL =="
DATABASE_URL="$DBURL" $PY manage.py loaddata "$WORK/fixture.xml" > "$WORK/load.log" 2>&1 \
    || { echo "LOADDATA FAILED — full log:"; cat "$WORK/load.log"; exit 1; }
tail -1 "$WORK/load.log"

echo "== 6/8 source-driven fixups (file fields, whitespace) =="
FIXUP_ALIAS=rehearsal $PY scripts/pg_postload_fixup.py | tail -2

echo "== 7/8 snapshot + diff =="
$PY scripts/migration_snapshot.py --json snapshots/pre-migration-sqlite.json | tail -1
DATABASE_URL="$DBURL" $PY scripts/migration_snapshot.py \
    --json snapshots/rehearsal-postgres.json | tail -1

$PY scripts/compare_snapshots.py \
    snapshots/pre-migration-sqlite.json snapshots/rehearsal-postgres.json

echo
echo "REHEARSAL COMPLETE — PostgreSQL cluster stopped; live SQLite untouched."
