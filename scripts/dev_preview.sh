#!/usr/bin/env bash
# Keep the EduData Hub preview server alive for as long as this machine lives.
#
# The preview VM can lose the web server (restart, idle kill, out of memory).
# This script supervises it: whenever waitress exits it is started again a few
# seconds later, and every start/stop is written to the log.
#
#   scripts/dev_preview.sh start    # start (or restart) in the background
#   scripts/dev_preview.sh status   # is the supervisor and server running?
#   scripts/dev_preview.sh stop     # stop supervisor, then the server
#   scripts/dev_preview.sh run      # run in the foreground
#   scripts/dev_preview.sh logs     # show the last lines of the log
set -u
cd "$(dirname "$0")/.."
ROOT=$(pwd)
PORT=${PORT:-3000}
RUN_DIR=${DEV_RUN_DIR:-/tmp/edudata-run}
PID_FILE="$RUN_DIR/supervisor.pid"
LOG="$RUN_DIR/dev.log"
if [ -x "$ROOT/.venv/bin/python" ]; then
  PYTHON=${PYTHON:-$ROOT/.venv/bin/python}
else
  PYTHON=${PYTHON:-python3}
fi
export PORT PYTHON

mkdir -p "$RUN_DIR"

# Development defaults: any host may reach the preview and Django runs without
# the production secret. Real deployments set these themselves, so only fill
# in values that are missing.
export DJANGO_DEBUG=${DJANGO_DEBUG:-1}
export DJANGO_SECRET_KEY=${DJANGO_SECRET_KEY:-insecure-preview-key-do-not-use-in-production}
export DJANGO_SERVE_MEDIA_FILES=${DJANGO_SERVE_MEDIA_FILES:-1}
# Compile templates once instead of re-reading every include per request. The
# supervisor restarts the server after a template edit, so nothing goes stale.
export DJANGO_CACHE_TEMPLATES=${DJANGO_CACHE_TEMPLATES:-1}

ensure_deps() {
  if "$PYTHON" -c "import django, waitress" >/dev/null 2>&1; then
    return 0
  fi
  echo "[supervisor] installing Python dependencies" >>"$LOG"
  if [ ! -x "$ROOT/.venv/bin/python" ]; then
    python3 -m venv "$ROOT/.venv" >>"$LOG" 2>&1
  fi
  PYTHON="$ROOT/.venv/bin/python"
  "$PYTHON" -m pip install -q -r "$ROOT/requirements.txt" waitress >>"$LOG" 2>&1
}

# Probe /healthz. Three outcomes are distinguished so the watchdog can never
# mistake a broken probe for a broken server (that bug restarted a healthy
# worker every 50 seconds, which showed up as intermittent "502 application
# isn't responding" and slow first loads after every restart):
#   0 = healthy, 1 = the app answered with an error, 2 = probe could not run
healthy() {
  "$PYTHON" - "$PORT" <<'PY' >/dev/null 2>&1
import sys, urllib.error, urllib.request
port = sys.argv[1]
try:
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=5) as resp:
        resp.read()
    sys.exit(0)
except urllib.error.HTTPError:
    sys.exit(1)          # the app is up but unhappy -> counts as a failure
except Exception:
    sys.exit(2)          # could not probe at all -> do not blame the app
PY
}

serve_forever() {
  trap 'exit 0' TERM INT
  ensure_deps
  while true; do
    # Self-heal first: if the workspace lost db.sqlite3 or media/ (they are
    # not in git), restore the newest good backup before Django starts.
    if ! "$PYTHON" manage.py ensure_live_data >>"$LOG" 2>&1; then
      echo "[supervisor] $(date -u '+%Y-%m-%dT%H:%M:%SZ') warning: data recovery check failed" >>"$LOG"
    fi
    "$PYTHON" manage.py migrate --noinput >>"$LOG" 2>&1
    # If an account still points at a photo that is missing from media/,
    # create a temporary placeholder so lists, avatars and ID cards do not
    # show a broken image. Existing files are never overwritten.
    if ! "$PYTHON" manage.py placeholder_photos >>"$LOG" 2>&1; then
      echo "[supervisor] $(date -u '+%Y-%m-%dT%H:%M:%SZ') warning: placeholder photo check failed" >>"$LOG"
    fi
    # Keep a local copy of the live database AND uploaded media in backups/
    # before serving. The workspace copy is not in git; without this snapshot
    # a fresh workspace starts with no accounts and no profile pictures.
    if ! "$PYTHON" manage.py snapshot_data --keep 14 --keep-media 14 >>"$LOG" 2>&1; then
      echo "[supervisor] $(date -u '+%Y-%m-%dT%H:%M:%SZ') warning: data snapshot failed; starting server anyway" >>"$LOG"
    fi
    echo "[supervisor] $(date -u '+%Y-%m-%dT%H:%M:%SZ') starting server on 0.0.0.0:$PORT" >>"$LOG"
    "$PYTHON" -m waitress --listen="0.0.0.0:$PORT" --threads=8 srms.wsgi:application >>"$LOG" 2>&1 &
    server=$!

    # Watchdog: a process that is still alive but no longer answering is the
    # "application isn't responding" state. Three failed probes in a row and
    # the worker is replaced instead of leaving the preview dark.
    fails=0
    while kill -0 "$server" 2>/dev/null; do
      sleep 15
      kill -0 "$server" 2>/dev/null || break
      healthy
      probe=$?
      if [ "$probe" -eq 0 ]; then
        fails=0
      elif [ "$probe" -eq 2 ]; then
        # Probe itself could not run (interpreter missing, timeout). Log it
        # but never kill the worker for it.
        echo "[supervisor] $(date -u '+%Y-%m-%dT%H:%M:%SZ') health probe unavailable; keeping server" >>"$LOG"
      else
        fails=$((fails + 1))
        echo "[supervisor] $(date -u '+%Y-%m-%dT%H:%M:%SZ') health probe failed ($fails/3)" >>"$LOG"
        if [ "$fails" -ge 3 ]; then
          echo "[supervisor] $(date -u '+%Y-%m-%dT%H:%M:%SZ') restarting unresponsive server" >>"$LOG"
          kill "$server" 2>/dev/null
          break
        fi
      fi
    done
    wait "$server" 2>/dev/null
    code=$?
    echo "[supervisor] $(date -u '+%Y-%m-%dT%H:%M:%SZ') server exited ($code); restarting in 3s" >>"$LOG"
    sleep 3
  done
}

running_pid() {
  [ -f "$PID_FILE" ] || return 1
  pid=$(cat "$PID_FILE" 2>/dev/null || true)
  [ -n "$pid" ] || return 1
  kill -0 "$pid" 2>/dev/null || return 1
  echo "$pid"
}

case "${1:-status}" in
  start)
    if pid=$(running_pid); then
      echo "Preview supervisor already running (pid $pid)"
    else
      # healthy must be exported too: serve_forever calls it, and a child bash
      # only sees the functions passed here.
      setsid nohup bash -c "$(declare -f ensure_deps healthy serve_forever); PORT=$PORT PYTHON=$PYTHON ROOT=$ROOT LOG=$LOG serve_forever" \
        >>"$LOG" 2>&1 &
      echo $! >"$PID_FILE"
      sleep 1
      echo "Preview supervisor started (pid $(cat "$PID_FILE")) on port $PORT"
    fi
    ;;
  stop)
    if pid=$(running_pid); then
      # Save the latest database and media before shutting down, so changes
      # made since the server started are not lost.
      "$PYTHON" manage.py snapshot_data --keep 14 --keep-media 14 >>"$LOG" 2>&1 || true
      kill "$pid" 2>/dev/null
      for _ in 1 2 3 4 5 6 7 8 9 10; do
        kill -0 "$pid" 2>/dev/null || break
        sleep 0.5
      done
      pkill -P "$pid" 2>/dev/null
      # The server is a grandchild (bash -c -> python). An orphaned one keeps
      # the SQLite database open in WAL mode, and rolling that journal back
      # later silently discarded committed writes (a changed password came
      # back). Take the whole tree down, and anything still holding our port
      # that runs from this checkout.
      for child in $(pgrep -P "$pid" 2>/dev/null); do
        pkill -P "$child" 2>/dev/null
      done
      port_pid=$(ss -ltnp 2>/dev/null | grep ":$PORT " | grep -o "pid=[0-9]*" | head -1 | cut -d= -f2)
      if [ -n "${port_pid:-}" ] && [ "$(readlink -f "/proc/$port_pid/cwd" 2>/dev/null)" = "$ROOT" ]; then
        kill "$port_pid" 2>/dev/null
      fi
      rm -f "$PID_FILE"
      echo "Preview supervisor stopped"
    else
      rm -f "$PID_FILE"
      echo "Preview supervisor was not running"
    fi
    ;;
  restart)
    "$0" stop
    "$0" start
    ;;
  ensure)
    # Idempotent: safe to run from a boot hook, a timer or by hand. Starts the
    # supervisor only when it is missing, and replaces it when it is alive but
    # the port no longer answers.
    if ! pid=$(running_pid); then
      "$0" start
    elif ! healthy; then
      echo "Preview supervisor pid $pid is not answering; restarting"
      "$0" restart
    else
      echo "Preview supervisor healthy (pid $pid) on port $PORT"
    fi
    ;;
  health)
    if healthy; then echo "OK http://127.0.0.1:$PORT/healthz"; else echo "UNHEALTHY http://127.0.0.1:$PORT/healthz"; exit 1; fi
    ;;
  status)
    if pid=$(running_pid); then
      echo "Preview supervisor running (pid $pid)"
    else
      echo "Preview supervisor is not running"
    fi
    if command -v ss >/dev/null 2>&1; then
      ss -ltnp 2>/dev/null | grep ":$PORT " || echo "Nothing is listening on port $PORT"
    fi
    ;;
  run)
    echo "Serving on 0.0.0.0:$PORT (Ctrl+C to stop); logging to $LOG"
    serve_forever
    ;;
  logs)
    tail -n "${2:-40}" "$LOG"
    ;;
  *)
    echo "Usage: $0 {start|stop|restart|ensure|health|status|run|logs}" >&2
    exit 2
    ;;
esac
