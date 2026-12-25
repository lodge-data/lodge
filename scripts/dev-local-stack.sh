#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
COMMAND="${1:-up}"

export LODGE_API_PORT="${LODGE_API_PORT:-8000}"
export LODGE_FRONTEND_PORT="${LODGE_FRONTEND_PORT:-5176}"
export LODGE_REALTIME_PORT="${LODGE_REALTIME_PORT:-1234}"
export LODGE_DRAMATIQ_PROMETHEUS_PORT="${LODGE_DRAMATIQ_PROMETHEUS_PORT:-$((LODGE_API_PORT + 2091))}"
export FIRECRAWL_PORT="${FIRECRAWL_PORT:-3002}"
export VITE_API_TARGET="${VITE_API_TARGET:-http://127.0.0.1:${LODGE_API_PORT}}"
export LODGE_FRONTEND_URL="${LODGE_FRONTEND_URL:-http://127.0.0.1:${LODGE_FRONTEND_PORT}}"
export LODGE_REALTIME_HOCUSPOCUS_WS_URL="${LODGE_REALTIME_HOCUSPOCUS_WS_URL:-ws://127.0.0.1:${LODGE_REALTIME_PORT}}"
export LODGE_REALTIME_HOCUSPOCUS_HEALTH_URL="${LODGE_REALTIME_HOCUSPOCUS_HEALTH_URL:-http://127.0.0.1:${LODGE_REALTIME_PORT}/health}"
export LODGE_FIRECRAWL_DEFAULT_BASE_URL="${LODGE_FIRECRAWL_DEFAULT_BASE_URL:-http://127.0.0.1:${FIRECRAWL_PORT}}"

eval "$("$ROOT/scripts/dev-local-env.sh" --print)"

RUN_DIR="${LODGE_LOCAL_STATE_DIR:-${ROOT}/.tmp/dev-local/${LODGE_LOCAL_WORKTREE_KEY:-$(basename "$ROOT")}}/run"
LOG_DIR="${RUN_DIR}/logs"
REDIS_COMPOSE_FILE="${RUN_DIR}/redis.compose.yml"
mkdir -p "$LOG_DIR"

pid_file() {
  printf "%s/%s.pid" "$RUN_DIR" "$1"
}

is_running() {
  local pid="$1"
  [ -n "$pid" ] && kill -0 "$pid" >/dev/null 2>&1
}

process_group_is_running() {
  local pgid="$1"
  [ -n "$pgid" ] && pgrep -g "$pgid" >/dev/null 2>&1
}

start_process() {
  local name="$1"
  shift
  local file
  file="$(pid_file "$name")"
  if [ -f "$file" ] && is_running "$(cat "$file")"; then
    echo "$name already running (pid $(cat "$file"))"
    return
  fi
  echo "Starting $name..."
  local pid
  pid="$(
    cd "$ROOT"
    env \
      LODGE_API_PORT="$LODGE_API_PORT" \
      LODGE_FRONTEND_PORT="$LODGE_FRONTEND_PORT" \
      LODGE_REALTIME_PORT="$LODGE_REALTIME_PORT" \
      LODGE_DRAMATIQ_PROMETHEUS_PORT="$LODGE_DRAMATIQ_PROMETHEUS_PORT" \
      dramatiq_prom_port="$LODGE_DRAMATIQ_PROMETHEUS_PORT" \
      dramatiq_prom_db="$RUN_DIR/dramatiq-prometheus" \
      dramatiq_prom_lock="$RUN_DIR/dramatiq-prometheus.lock" \
      REALTIME_PORT="$LODGE_REALTIME_PORT" \
      VITE_API_TARGET="$VITE_API_TARGET" \
      LODGE_FRONTEND_URL="$LODGE_FRONTEND_URL" \
      LODGE_REALTIME_HOCUSPOCUS_WS_URL="$LODGE_REALTIME_HOCUSPOCUS_WS_URL" \
      LODGE_REALTIME_HOCUSPOCUS_HEALTH_URL="$LODGE_REALTIME_HOCUSPOCUS_HEALTH_URL" \
      LODGE_FIRECRAWL_DEFAULT_BASE_URL="$LODGE_FIRECRAWL_DEFAULT_BASE_URL" \
      python3 - "$LOG_DIR/${name}.log" "$@" <<'PY'
import os
import subprocess
import sys

log_path = sys.argv[1]
command = sys.argv[2:]
log = open(log_path, "ab", buffering=0)
process = subprocess.Popen(
    command,
    cwd=os.getcwd(),
    env=os.environ.copy(),
    stdin=subprocess.DEVNULL,
    stdout=log,
    stderr=subprocess.STDOUT,
    start_new_session=True,
)
print(process.pid)
PY
  )"
  echo "$pid" >"$file"
  echo "$name pid $(cat "$file"), log $LOG_DIR/${name}.log"
}

stop_process() {
  local name="$1"
  local file
  file="$(pid_file "$name")"
  if [ ! -f "$file" ]; then
    return
  fi
  local pid
  pid="$(cat "$file")"
  if is_running "$pid"; then
    echo "Stopping $name (pid $pid)..."
    local pgid
    pgid="$(ps -o pgid= -p "$pid" 2>/dev/null | tr -d '[:space:]')"
    if [ "$pgid" = "$pid" ]; then
      kill -TERM "-$pgid" >/dev/null 2>&1 || true
    else
      kill -TERM "$pid" >/dev/null 2>&1 || true
    fi
    for _ in {1..20}; do
      if [ "$pgid" = "$pid" ]; then
        process_group_is_running "$pgid" || break
      elif ! is_running "$pid"; then
        break
      fi
      sleep 0.25
    done
    if [ "$pgid" = "$pid" ] && process_group_is_running "$pgid"; then
      kill -KILL "-$pgid" >/dev/null 2>&1 || true
    elif is_running "$pid"; then
      kill -KILL "$pid" >/dev/null 2>&1 || true
    fi
  fi
  rm -f "$file"
}

kill_port() {
  local port="$1"
  if ! command -v lsof >/dev/null 2>&1; then
    return
  fi
  local pids
  pids="$(lsof -tiTCP:"$port" -sTCP:LISTEN 2>/dev/null | tr '\n' ' ' || true)"
  if [ -z "$pids" ]; then
    return
  fi
  echo "Stopping listeners on port $port: $pids"
  # shellcheck disable=SC2086
  kill $pids >/dev/null 2>&1 || true
}

wait_for_url() {
  local label="$1"
  local url="$2"
  local timeout="${3:-60}"
  local deadline=$((SECONDS + timeout))
  until curl -fsS "$url" >/dev/null 2>&1; do
    if [ "$SECONDS" -ge "$deadline" ]; then
      echo "$label did not become reachable at $url" >&2
      return 1
    fi
    sleep 1
  done
  echo "$label reachable at $url"
}

port_is_open() {
  local host="$1"
  local port="$2"
  python3 - "$host" "$port" <<'PY'
import socket
import sys

host = sys.argv[1]
port = int(sys.argv[2])
with socket.socket() as sock:
    sock.settimeout(1)
    try:
        sock.connect((host, port))
    except OSError:
        raise SystemExit(1)
PY
}

start_redis() {
  if port_is_open 127.0.0.1 6379; then
    echo "Redis already reachable at redis://127.0.0.1:6379/0"
    return
  fi
  if ! command -v docker >/dev/null 2>&1 || ! docker info >/dev/null 2>&1; then
    echo "Redis is not reachable and Docker is unavailable. Start Redis or Docker, then retry." >&2
    exit 1
  fi
  cat >"$REDIS_COMPOSE_FILE" <<YAML
name: lodge-local-redis-${LODGE_LOCAL_WORKTREE_KEY:-$(basename "$ROOT")}
services:
  redis:
    image: redis:7-alpine
    restart: unless-stopped
    ports:
      - "127.0.0.1:6379:6379"
YAML
  docker compose -f "$REDIS_COMPOSE_FILE" up -d
  for _ in {1..30}; do
    if port_is_open 127.0.0.1 6379; then
      echo "Redis started at redis://127.0.0.1:6379/0"
      return
    fi
    sleep 1
  done
  echo "Redis did not become reachable at redis://127.0.0.1:6379/0" >&2
  exit 1
}

stop_redis() {
  if [ -f "$REDIS_COMPOSE_FILE" ]; then
    docker compose -f "$REDIS_COMPOSE_FILE" down || true
  fi
}

print_status() {
  for name in api worker scheduler frontend realtime; do
    local file
    file="$(pid_file "$name")"
    if [ -f "$file" ] && is_running "$(cat "$file")"; then
      echo "$name running (pid $(cat "$file"))"
    else
      echo "$name stopped"
    fi
  done
  if port_is_open 127.0.0.1 6379; then
    echo "redis reachable at redis://127.0.0.1:6379/0"
  else
    echo "redis stopped"
  fi
  "$ROOT/scripts/dev-local-firecrawl.sh" status || true
  echo
  echo "API:       http://127.0.0.1:${LODGE_API_PORT}"
  echo "Frontend: http://127.0.0.1:${LODGE_FRONTEND_PORT}"
  echo "Realtime: ws://127.0.0.1:${LODGE_REALTIME_PORT}"
  echo "Firecrawl: ${LODGE_FIRECRAWL_DEFAULT_BASE_URL}"
  echo "Logs:     $LOG_DIR"
}

case "$COMMAND" in
  up | start)
    "$ROOT/scripts/dev-local-db.sh"
    start_redis
    "$ROOT/scripts/dev-local-backend-runtime.sh" prepare
    # The API's own migration path: upgrade to head as the schema owner, then
    # provision the runtime role the seed and the app connect as. Plain
    # alembic skips the role, so a fresh database could not be seeded.
    "$ROOT/scripts/dev-local-env.sh" -- "$ROOT/scripts/dev-local-backend-runtime.sh" exec \
      python -c "from backend.app_database import run_migrations; run_migrations()"
    "$ROOT/scripts/dev-local-env.sh" -- "$ROOT/scripts/dev-local-backend-runtime.sh" exec \
      python -m backend.scripts.seeds.seed
    # Best-effort, like the down path already is. Firecrawl is an optional
    # crawler sidecar that needs Docker; a missing Docker daemon should not
    # stop the API, worker, and frontend from coming up.
    "$ROOT/scripts/dev-local-firecrawl.sh" up || \
      echo "Firecrawl unavailable; continuing without it." >&2
    start_process api "$ROOT/scripts/dev-local-api.sh"
    start_process worker "$ROOT/scripts/dev-local-env.sh" -- "$ROOT/scripts/dev-local-backend-runtime.sh" exec \
      python -m dramatiq backend.workers --processes 2 --threads 4
    start_process scheduler "$ROOT/scripts/dev-local-env.sh" -- "$ROOT/scripts/dev-local-backend-runtime.sh" exec \
      python -m backend.workers.scheduler
    start_process realtime "$ROOT/scripts/dev-local-realtime.sh"
    start_process frontend "$ROOT/scripts/dev-local-frontend.sh"
    wait_for_url "API" "http://127.0.0.1:${LODGE_API_PORT}/healthz/live" 90 || true
    wait_for_url "Frontend" "http://127.0.0.1:${LODGE_FRONTEND_PORT}" 90 || true
    # Record which worktree is now under load, outside every worktree, so a
    # later ``git checkout`` here can be warned about instead of silently
    # reloading these processes onto another branch.
    "$ROOT/scripts/dev-stack-registry.sh" register \
      --root "$ROOT" \
      --ports "${LODGE_API_PORT},${LODGE_FRONTEND_PORT},${LODGE_REALTIME_PORT}" \
      --pids "$(cat "$(pid_file api)" 2>/dev/null || true),$(cat "$(pid_file frontend)" 2>/dev/null || true)" \
      || true
    print_status
    ;;
  down | stop)
    stop_process frontend
    stop_process realtime
    stop_process scheduler
    stop_process worker
    stop_process api
    "$ROOT/scripts/dev-local-firecrawl.sh" down || true
    stop_redis
    kill_port "$LODGE_FRONTEND_PORT"
    kill_port "$LODGE_REALTIME_PORT"
    kill_port "$LODGE_API_PORT"
    kill_port "$FIRECRAWL_PORT"
    "$ROOT/scripts/dev-stack-registry.sh" unregister --root "$ROOT" || true
    echo "Local Lodge stack stopped. Databases and volumes were preserved."
    ;;
  clean)
    "$0" down
    rm -rf "$RUN_DIR"
    echo "Local run logs and pid files removed."
    ;;
  restart)
    "$0" down
    "$0" up
    ;;
  status)
    print_status
    ;;
  logs)
    if [ "${2:-}" = "firecrawl" ]; then
      "$ROOT/scripts/dev-local-firecrawl.sh" logs
    else
      tail -f "$LOG_DIR"/*.log
    fi
    ;;
  *)
    cat >&2 <<EOF
Usage: $0 [up|down|clean|restart|status|logs]

Starts host-native Lodge API, worker, scheduler, frontend, realtime, and the local Docker Firecrawl sidecar.
Defaults:
  API       http://127.0.0.1:8000
  Frontend  http://127.0.0.1:5176
  Realtime  ws://127.0.0.1:1234
  Firecrawl http://127.0.0.1:3002
EOF
    exit 2
    ;;
esac
