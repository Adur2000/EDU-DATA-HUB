#!/usr/bin/env bash
# Start the preview server and a public tunnel together, then print the link.
#
# The link is temporary: it dies when the machine or the tunnel stops. Run this
# script again after any restart to get a working link.
#
#   scripts/public_link.sh            # start server + tunnel, print the link
#   scripts/public_link.sh start      # the same
#   scripts/public_link.sh url        # print the current link, if it is alive
#   scripts/public_link.sh status     # server and tunnel state, and the link
#   scripts/public_link.sh stop       # stop the tunnel and watcher (the server stays)
#   scripts/public_link.sh logs       # last lines of the tunnel log
#   scripts/public_link.sh watch      # start the watcher that repairs the link
#   scripts/public_link.sh unwatch    # stop the watcher
#   scripts/public_link.sh watch-logs # last lines of the watcher log
#
# The watcher checks the public link every 30 seconds. If it fails 3 checks in
# a row (for example Cloudflare error 1033), the watcher opens a new tunnel.
# The new link is written to $RUN_DIR/public_link.txt and to the watcher log.
#
# Two tunnel services are used, in order: Cloudflare, then Serveo. The
# Cloudflare one sometimes refuses a new link for a while (error 429), so the
# script falls back to Serveo without waiting. Both give a link that works in
# any browser: neither is behind the Freebuff preview gate. The link is
# public, but every page still asks for the normal app login.
set -u
cd "$(dirname "$0")/.."
ROOT=$(pwd)
PORT=${PORT:-3000}
RUN_DIR=${DEV_RUN_DIR:-/tmp/edudata-run}
BIN_DIR=${TUNNEL_BIN_DIR:-$RUN_DIR/bin}
CLOUDFLARED=${CLOUDFLARED:-$BIN_DIR/cloudflared}
LOG="$RUN_DIR/tunnel.log"
PID_FILE="$RUN_DIR/tunnel.pid"
URL_LOG="$RUN_DIR/tunnel.url"
LINK_FILE="$RUN_DIR/public_link.txt"
WATCH_PID_FILE="$RUN_DIR/tunnel_watch.pid"
WATCH_LOG="$RUN_DIR/tunnel_watch.log"
WATCH_INTERVAL=${WATCH_INTERVAL:-30}
WATCH_FAILS=${WATCH_FAILS:-3}
KNOWN_HOSTS="$RUN_DIR/known_hosts"
WAIT_SECONDS=${TUNNEL_WAIT_SECONDS:-45}

mkdir -p "$RUN_DIR" "$BIN_DIR"

say() { printf '%s\n' "$*"; }
# Progress goes to stderr, so it never mixes with a link captured in $(...).
note() { printf '%s\n' "$*" >&2; }
fail() { printf '%s\n' "$*" >&2; exit 1; }

tunnel_pid() {
  [ -f "$PID_FILE" ] || return 1
  pid=$(cat "$PID_FILE" 2>/dev/null || true)
  [ -n "${pid:-}" ] || return 1
  kill -0 "$pid" 2>/dev/null || return 1
  printf '%s\n' "$pid"
}

current_url() {
  if tunnel_pid >/dev/null && [ -s "$URL_LOG" ]; then
    tail -1 "$URL_LOG"
    return 0
  fi
  return 1
}

stop_tunnel() {
  if pid=$(tunnel_pid); then
    kill "$pid" 2>/dev/null
    for _ in 1 2 3 4 5 6 7 8 9 10; do
      kill -0 "$pid" 2>/dev/null || break
      sleep 0.5
    done
    kill -9 "$pid" 2>/dev/null
  fi
  rm -f "$PID_FILE" "$URL_LOG"
  # Stray tunnels from an older run would keep the old link open.
  pkill -f "cloudflared tunnel --url http://127.0.0.1:$PORT" 2>/dev/null
  pkill -f "ssh .*-R 80:localhost:$PORT" 2>/dev/null
  return 0
}

# ── Tunnel 1: Cloudflare ────────────────────────────────────────────────────
get_cloudflared() {
  [ -x "$CLOUDFLARED" ] && return 0
  command -v curl >/dev/null 2>&1 || return 1
  arch=$(uname -m)
  case "$arch" in
    x86_64|amd64) file=cloudflared-linux-amd64 ;;
    aarch64|arm64) file=cloudflared-linux-arm64 ;;
    *) return 1 ;;
  esac
  note "Downloading the Cloudflare tunnel program (one time)…"
  curl -fsSL -o "$CLOUDFLARED" \
    "https://github.com/cloudflare/cloudflared/releases/latest/download/$file" \
    >/dev/null 2>&1 || return 1
  chmod +x "$CLOUDFLARED"
}

start_cloudflare() {
  get_cloudflared || return 1
  note "Opening a Cloudflare tunnel…"
  "$CLOUDFLARED" tunnel --url "http://127.0.0.1:$PORT" --no-autoupdate \
    >>"$LOG" 2>&1 &
  printf '%s\n' "$!" >"$PID_FILE"
  wait_for 'https://[a-z0-9-]+\.trycloudflare\.com'
}

# ── Tunnel 2: Serveo over ssh ───────────────────────────────────────────────
start_serveo() {
  command -v ssh >/dev/null 2>&1 || return 1
  note "Opening a Serveo tunnel…"
  ssh -o StrictHostKeyChecking=no -o UserKnownHostsFile="$KNOWN_HOSTS" \
      -o ServerAliveInterval=30 -o ServerAliveCountMax=3 \
      -o ExitOnForwardFailure=yes -T -R "80:localhost:$PORT" serveo.net \
      >>"$LOG" 2>&1 &
  printf '%s\n' "$!" >"$PID_FILE"
  wait_for 'https://[a-z0-9.-]*serveo[a-z.]*\.(net|com)'
}

# Read the log until the service prints a link, or the process gives up.
wait_for() {
  pattern=$1
  waited=0
  while [ "$waited" -lt "$WAIT_SECONDS" ]; do
    url=$(grep -Eo "$pattern" "$LOG" 2>/dev/null | tail -1)
    if [ -n "${url:-}" ]; then
      printf '%s\n' "$url" >"$URL_LOG"
      say "$url"
      return 0
    fi
    if ! tunnel_pid >/dev/null; then
      return 1          # it stopped (for example the Cloudflare 429 refusal)
    fi
    sleep 2
    waited=$((waited + 2))
  done
  return 1
}

watcher_pid() {
  [ -f "$WATCH_PID_FILE" ] || return 1
  pid=$(cat "$WATCH_PID_FILE" 2>/dev/null || true)
  [ -n "${pid:-}" ] || return 1
  kill -0 "$pid" 2>/dev/null || return 1
  printf '%s\n' "$pid"
}

stop_watcher() {
  if pid=$(watcher_pid); then
    kill "$pid" 2>/dev/null
    for _ in 1 2 3 4 5 6; do
      kill -0 "$pid" 2>/dev/null || break
      sleep 0.5
    done
    kill -9 "$pid" 2>/dev/null
  fi
  rm -f "$WATCH_PID_FILE"
  return 0
}

# 0 = the public link answers, 1 = it does not.
public_link_ok() {
  curl -fsS -o /dev/null --max-time 10 "$1/healthz" >/dev/null 2>&1
}

start_watcher() {
  if pid=$(watcher_pid); then
    note "Tunnel watcher already running (pid $pid)."
    return 0
  fi
  : >>"$WATCH_LOG"
  setsid nohup bash "$ROOT/scripts/public_link.sh" _watch >>"$WATCH_LOG" 2>&1 &
  printf '%s\n' "$!" >"$WATCH_PID_FILE"
  note "Tunnel watcher started. It checks the link every ${WATCH_INTERVAL}s."
  note "Watcher log:  $WATCH_LOG"
}

watch_loop() {
  trap 'exit 0' TERM INT
  echo "[watch] $(date -u '+%Y-%m-%dT%H:%M:%SZ') watcher started (interval ${WATCH_INTERVAL}s, fails ${WATCH_FAILS})" >>"$WATCH_LOG"
  fails=0
  while true; do
    sleep "$WATCH_INTERVAL"
    if url=$(current_url) && public_link_ok "$url"; then
      fails=0
      continue
    fi
    fails=$((fails + 1))
    echo "[watch] $(date -u '+%Y-%m-%dT%H:%M:%SZ') public link check failed ($fails/$WATCH_FAILS): ${url:-no link}" >>"$WATCH_LOG"
    if [ "$fails" -lt "$WATCH_FAILS" ]; then
      continue
    fi
    echo "[watch] $(date -u '+%Y-%m-%dT%H:%M:%SZ') restarting tunnel" >>"$WATCH_LOG"
    bash "$ROOT/scripts/public_link.sh" start >>"$WATCH_LOG" 2>&1
    fails=0
    if url=$(current_url); then
      echo "[watch] $(date -u '+%Y-%m-%dT%H:%M:%SZ') new public link: $url/login/" >>"$WATCH_LOG"
    else
      echo "[watch] $(date -u '+%Y-%m-%dT%H:%M:%SZ') no link yet; will try again" >>"$WATCH_LOG"
    fi
  done
}

start_all() {
  note "Starting the preview server…"
  bash "$ROOT/scripts/dev_preview.sh" ensure
  for _ in $(seq 1 30); do
    curl -fsS -o /dev/null --max-time 3 "http://127.0.0.1:$PORT/healthz" 2>/dev/null && break
    sleep 1
  done
  stop_tunnel
  : >"$LOG"

  url=$(start_cloudflare || true)
  if [ -z "$url" ]; then
    note "Cloudflare did not give a link. Using Serveo instead."
    stop_tunnel
    url=$(start_serveo || true)
  fi
  [ -n "$url" ] || fail "Could not get a public link. Run this again in a minute."
  printf '%s\n' "$url/login/" >"$LINK_FILE"

  # A brand-new link can take a few seconds to answer while DNS settles.
  code=000
  for _ in $(seq 1 20); do
    code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 "$url/login/" || true)
    [ "$code" = "200" ] && break
    sleep 2
  done
  say ""
  say "Public link:  $url"
  say "Login page:   $url/login/"
  say "Server check: HTTP $code (200 means it is working)"
  say ""
  say "This link is public and temporary. It stops when the machine restarts."
  say "Run scripts/public_link.sh again after a restart to get a new link."
  say "Latest link is saved in: $LINK_FILE"
  start_watcher
}

case "${1:-start}" in
  start|restart)
    start_all
    ;;
  watch)
    WATCH_PID_FILE=$WATCH_PID_FILE WATCH_LOG=$WATCH_LOG start_watcher
    ;;
  unwatch)
    stop_watcher
    say "Tunnel watcher stopped."
    ;;
  watch-logs)
    tail -n "${2:-40}" "$WATCH_LOG" 2>/dev/null || say "No watcher log yet."
    ;;
  _watch)
    # Internal: the background watcher loop.
    watch_loop
    ;;
  url)
    if url=$(current_url); then
      say "$url"
    else
      fail "No live link. Run scripts/public_link.sh to make one."
    fi
    ;;
  status)
    bash "$ROOT/scripts/dev_preview.sh" status
    if pid=$(tunnel_pid); then
      say "Tunnel running (pid $pid)."
      say "Public link:  $(current_url || echo 'not ready yet')"
    else
      say "Tunnel is not running."
      say "No public link. Run scripts/public_link.sh to make one."
    fi
    if pid=$(watcher_pid); then
      say "Tunnel watcher running (pid $pid)."
    else
      say "Tunnel watcher is not running."
    fi
    if [ -s "$LINK_FILE" ]; then
      say "Latest link:  $(cat "$LINK_FILE")"
    fi
    ;;
  stop)
    stop_watcher
    stop_tunnel
    say "Tunnel and watcher stopped. The preview server is still running."
    ;;
  logs)
    tail -n "${2:-40}" "$LOG" 2>/dev/null || say "No tunnel log yet."
    ;;
  *)
    say "Usage: $0 {start|restart|url|status|stop|logs|watch|unwatch|watch-logs}" >&2
    exit 2
    ;;
esac
