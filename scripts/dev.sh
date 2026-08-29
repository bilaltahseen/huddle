#!/usr/bin/env bash
# Start/stop/inspect the dev servers out-of-band, so "is it running?" is a
# question the filesystem answers rather than one an agent has to remember.
#
#   ./scripts/dev.sh start|stop|restart|status|logs [api|web|all]
#
# Each service runs in its own process group (see `set -m` below) and records
# its PID in .dev/<svc>.pid. Killing the group is what actually reaps the tree:
# `uv run` and `npm run` are both wrappers, and killing the wrapper alone
# orphans the uvicorn/vite child that is holding the port.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RUN_DIR="$ROOT/.dev"
SERVICES=(api web)

# PORT lives in .env alongside the API key; read only the one line we need.
API_PORT="${API_PORT:-$(sed -n 's/^PORT=//p' "$ROOT/.env" 2>/dev/null | head -n1)}"
API_PORT="${API_PORT:-8000}"
WEB_PORT="${WEB_PORT:-5173}"

svc_port() { [[ "$1" == api ]] && echo "$API_PORT" || echo "$WEB_PORT"; }
pid_file() { echo "$RUN_DIR/$1.pid"; }
log_file() { echo "$RUN_DIR/$1.log"; }

svc_cmd() {
  case "$1" in
    # --port keeps the URL we report honest; vite's --strictPort stops it
    # silently sliding to 5174 when the port is taken.
    api) echo "cd '$ROOT' && exec uv run fastapi dev api/app/main.py --port $API_PORT" ;;
    web) echo "cd '$ROOT/web' && exec npm run dev -- --port $WEB_PORT --strictPort" ;;
  esac
}

is_running() {
  local pf; pf="$(pid_file "$1")"
  [[ -f "$pf" ]] || return 1
  local pid; pid="$(cat "$pf" 2>/dev/null)"
  [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null
}

status_one() {
  local svc="$1" port; port="$(svc_port "$svc")"
  if is_running "$svc"; then
    local serving="not yet listening"
    nc -z localhost "$port" 2>/dev/null && serving="http://localhost:$port"
    printf '%-4s RUNNING  pid=%s  %s  log=%s\n' \
      "$svc" "$(cat "$(pid_file "$svc")")" "$serving" "$(log_file "$svc")"
  else
    rm -f "$(pid_file "$svc")"
    # A live port with no pid file of ours means someone else's process owns it.
    if nc -z localhost "$port" 2>/dev/null; then
      printf '%-4s STOPPED  (port %s is in use by something we did not start)\n' "$svc" "$port"
    else
      printf '%-4s STOPPED  port=%s\n' "$svc" "$port"
    fi
  fi
}

start_one() {
  local svc="$1"
  if is_running "$svc"; then status_one "$svc"; return 0; fi
  mkdir -p "$RUN_DIR"
  : > "$(log_file "$svc")"
  # Job control puts the child in its own process group (PGID == its PID) so
  # stop() can signal the whole tree. macOS has no setsid; this is the portable
  # equivalent.
  set -m
  bash -c "$(svc_cmd "$svc")" >>"$(log_file "$svc")" 2>&1 &
  local pid=$!
  set +m
  echo "$pid" > "$(pid_file "$svc")"
  # Give it a moment to bind or die, so status reports something meaningful.
  local i
  for i in 1 2 3 4 5 6 7 8 9 10; do
    nc -z localhost "$(svc_port "$svc")" 2>/dev/null && break
    is_running "$svc" || break
    sleep 0.5
  done
  status_one "$svc"
  is_running "$svc" || { echo "--- last 20 lines of $(log_file "$svc") ---"; tail -n 20 "$(log_file "$svc")"; return 1; }
}

stop_one() {
  local svc="$1" pf; pf="$(pid_file "$svc")"
  if ! is_running "$svc"; then rm -f "$pf"; printf '%-4s STOPPED\n' "$svc"; return 0; fi
  local pid; pid="$(cat "$pf")"
  kill -TERM "-$pid" 2>/dev/null || kill -TERM "$pid" 2>/dev/null || true
  local i
  for i in $(seq 1 20); do is_running "$svc" || break; sleep 0.25; done
  if is_running "$svc"; then
    kill -KILL "-$pid" 2>/dev/null || kill -KILL "$pid" 2>/dev/null || true
    sleep 0.25
  fi
  rm -f "$pf"
  printf '%-4s STOPPED\n' "$svc"
}

# Sets TARGETS in this shell rather than printing: a bad argument must exit the
# script, and an `exit` inside $(...) only kills the subshell.
resolve() {
  case "${1:-all}" in
    all) TARGETS=("${SERVICES[@]}") ;;
    api|web) TARGETS=("$1") ;;
    *) echo "unknown service: $1 (expected api, web, or all)" >&2; exit 1 ;;
  esac
}

action="${1:-status}"
resolve "${2:-all}"

case "$action" in
  start)   for s in "${TARGETS[@]}"; do start_one "$s"; done ;;
  stop)    for s in "${TARGETS[@]}"; do stop_one "$s"; done ;;
  restart) for s in "${TARGETS[@]}"; do stop_one "$s"; start_one "$s"; done ;;
  status)  for s in "${TARGETS[@]}"; do status_one "$s"; done ;;
  logs)
    n="${3:-80}"
    for s in "${TARGETS[@]}"; do
      echo "=== $s ==="
      tail -n "$n" "$(log_file "$s")" 2>/dev/null || echo "(no log yet)"
    done ;;
  *) echo "usage: $0 {start|stop|restart|status|logs} [api|web|all]" >&2; exit 1 ;;
esac
