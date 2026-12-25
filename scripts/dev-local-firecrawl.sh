#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
COMMAND="${1:-up}"

eval "$("$ROOT/scripts/dev-local-env.sh" --print)"

FIRECRAWL_PORT="${FIRECRAWL_PORT:-3002}"
STATE_DIR="${LODGE_LOCAL_STATE_DIR:-${ROOT}/.tmp/dev-local/${LODGE_LOCAL_WORKTREE_KEY:-$(basename "$ROOT")}}/firecrawl"
COMPOSE_FILE="${STATE_DIR}/docker-compose.yml"
PROJECT_NAME="lodge-firecrawl-${LODGE_LOCAL_WORKTREE_KEY:-$(basename "$ROOT")}"

# Keep AI credentials out of the generated compose file. Compose expands the
# literal placeholders below from this process environment at launch time.
export OPENAI_API_KEY="${FIRECRAWL_OPENAI_API_KEY:-}"
export OPENAI_BASE_URL="${FIRECRAWL_OPENAI_BASE_URL:-}"
export MODEL_NAME="${FIRECRAWL_MODEL_NAME:-}"

mkdir -p "$STATE_DIR"

write_compose() {
  cat >"$COMPOSE_FILE" <<YAML
name: ${PROJECT_NAME}
services:
  api:
    image: ghcr.io/firecrawl/firecrawl:latest
    restart: unless-stopped
    ports:
      - "127.0.0.1:${FIRECRAWL_PORT}:3002"
    environment:
      HOST: "0.0.0.0"
      PORT: "3002"
      ENV: "local"
      REDIS_URL: "redis://redis:6379"
      REDIS_RATE_LIMIT_URL: "redis://redis:6379"
      REDIS_EVICT_URL: "redis://redis:6379"
      PLAYWRIGHT_MICROSERVICE_URL: "http://playwright-service:3000/scrape"
      NUQ_DATABASE_URL: "postgresql://postgres:postgres@nuq-postgres:5432/postgres"
      NUQ_DATABASE_URL_LISTEN: "postgresql://postgres:postgres@nuq-postgres:5432/postgres"
      NUQ_RABBITMQ_URL: "amqp://guest:guest@rabbitmq:5672"
      SELF_HOSTED_WEBHOOK_URL: "http://api:3002"
      NUM_WORKERS_PER_QUEUE: "${FIRECRAWL_NUM_WORKERS_PER_QUEUE:-1}"
      NUQ_WORKER_COUNT: "${FIRECRAWL_NUQ_WORKER_COUNT:-1}"
      MAX_CONCURRENT_PAGES: "${FIRECRAWL_MAX_CONCURRENT_PAGES:-1}"
      CRAWL_CONCURRENT_REQUESTS: "${FIRECRAWL_CRAWL_CONCURRENT_REQUESTS:-1}"
      MAX_CONCURRENT_JOBS: "${FIRECRAWL_MAX_CONCURRENT_JOBS:-1}"
      BROWSER_POOL_SIZE: "${FIRECRAWL_BROWSER_POOL_SIZE:-1}"
      HARNESS_STARTUP_TIMEOUT_MS: "${FIRECRAWL_HARNESS_STARTUP_TIMEOUT_MS:-180000}"
      MAX_RAM: "${FIRECRAWL_MAX_RAM:-0.95}"
      MAX_CPU: "${FIRECRAWL_MAX_CPU:-0.95}"
      OPENAI_API_KEY: "\${OPENAI_API_KEY:-}"
      OPENAI_BASE_URL: "\${OPENAI_BASE_URL:-}"
      MODEL_NAME: "\${MODEL_NAME:-}"
    depends_on:
      redis:
        condition: service_started
      rabbitmq:
        condition: service_healthy
      nuq-postgres:
        condition: service_started
      playwright-service:
        condition: service_started
  playwright-service:
    image: ghcr.io/firecrawl/playwright-service:latest
    restart: unless-stopped
    environment:
      PORT: "3000"
      BROWSER_POOL_SIZE: "${FIRECRAWL_BROWSER_POOL_SIZE:-1}"
  redis:
    image: redis:alpine
    restart: unless-stopped
  rabbitmq:
    image: rabbitmq:3-management
    restart: unless-stopped
    healthcheck:
      test: ["CMD", "rabbitmq-diagnostics", "check_port_connectivity"]
      interval: 10s
      timeout: 5s
      retries: 10
  nuq-postgres:
    image: ghcr.io/firecrawl/nuq-postgres:latest
    restart: unless-stopped
    environment:
      POSTGRES_USER: postgres
      POSTGRES_PASSWORD: postgres
      POSTGRES_DB: postgres
    volumes:
      - firecrawl-postgres:/var/lib/postgresql/data
volumes:
  firecrawl-postgres:
YAML
}

compose() {
  docker compose -f "$COMPOSE_FILE" "$@"
}

kill_firecrawl_port() {
  if ! command -v lsof >/dev/null 2>&1; then
    return
  fi
  local pids
  pids="$(lsof -tiTCP:"$FIRECRAWL_PORT" -sTCP:LISTEN 2>/dev/null | tr '\n' ' ' || true)"
  if [ -z "$pids" ]; then
    return
  fi
  echo "Stopping listeners on Firecrawl port ${FIRECRAWL_PORT}: ${pids}"
  # shellcheck disable=SC2086
  kill $pids >/dev/null 2>&1 || true
}

wait_for_firecrawl() {
  local deadline=$((SECONDS + ${FIRECRAWL_START_TIMEOUT_SECONDS:-180}))
  until curl -fsS "http://127.0.0.1:${FIRECRAWL_PORT}/" >/dev/null 2>&1; do
    if [ "$SECONDS" -ge "$deadline" ]; then
      echo "Firecrawl did not become reachable at http://127.0.0.1:${FIRECRAWL_PORT}" >&2
      echo "Recent logs:" >&2
      compose logs --tail 80 api >&2 || true
      exit 1
    fi
    sleep 2
  done
}

case "$COMMAND" in
  up | start)
    if ! command -v docker >/dev/null 2>&1; then
      echo "Docker is required for local Firecrawl." >&2
      exit 127
    fi
    if ! docker info >/dev/null 2>&1; then
      echo "Docker is not running. Start Docker or Colima, then retry." >&2
      exit 1
    fi
    if curl -fsS "http://127.0.0.1:${FIRECRAWL_PORT}/" >/dev/null 2>&1; then
      echo "Firecrawl is already reachable at http://127.0.0.1:${FIRECRAWL_PORT}"
      echo "Use this for Lodge: LODGE_FIRECRAWL_DEFAULT_BASE_URL=http://127.0.0.1:${FIRECRAWL_PORT}"
      exit 0
    fi
    write_compose
    compose up -d
    wait_for_firecrawl
    echo "Firecrawl is running at http://127.0.0.1:${FIRECRAWL_PORT}"
    echo "Use this for Lodge: LODGE_FIRECRAWL_DEFAULT_BASE_URL=http://127.0.0.1:${FIRECRAWL_PORT}"
    ;;
  down | stop)
    if [ -f "$COMPOSE_FILE" ]; then
      compose down
    else
      echo "No local Firecrawl compose file found at $COMPOSE_FILE"
    fi
    kill_firecrawl_port
    ;;
  restart)
    "$0" down
    "$0" up
    ;;
  status)
    if [ -f "$COMPOSE_FILE" ]; then
      compose ps
    else
      echo "Local Firecrawl has not been initialized."
    fi
    if curl -fsS "http://127.0.0.1:${FIRECRAWL_PORT}/" >/dev/null 2>&1; then
      echo "Firecrawl reachable at http://127.0.0.1:${FIRECRAWL_PORT}"
    else
      echo "Firecrawl not reachable at http://127.0.0.1:${FIRECRAWL_PORT}"
    fi
    ;;
  logs)
    if [ ! -f "$COMPOSE_FILE" ]; then
      echo "Local Firecrawl has not been initialized." >&2
      exit 1
    fi
    compose logs -f "${@:2}"
    ;;
  *)
    cat >&2 <<EOF
Usage: $0 [up|down|restart|status|logs]

Environment:
  FIRECRAWL_PORT=3002
  FIRECRAWL_MAX_CONCURRENT_PAGES=1
  FIRECRAWL_MAX_RAM=0.95
  FIRECRAWL_OPENAI_API_KEY=...  # required for self-hosted JSON extraction
  FIRECRAWL_OPENAI_BASE_URL=... # optional OpenAI-compatible endpoint
  FIRECRAWL_MODEL_NAME=...      # optional compatible extraction model
EOF
    exit 2
    ;;
esac
