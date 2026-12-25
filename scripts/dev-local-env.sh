#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

load_dotenv_defaults() {
  local env_file="$1"
  local line name value
  [ -f "$env_file" ] || return 0
  while IFS= read -r line || [ -n "$line" ]; do
    line="${line%$'\r'}"
    case "$line" in
      "" | \#*) continue ;;
    esac
    name="${line%%=*}"
    value="${line#*=}"
    if [[ ! "$name" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]]; then
      continue
    fi
    if [ -z "${!name+x}" ]; then
      value="${value//\$PATH/$PATH}"
      export "$name=$value"
    fi
  done < "$env_file"
}

load_dotenv_defaults "$ROOT/.env"

sanitize() {
  local value="$1"
  value="$(printf "%s" "$value" | tr '[:upper:]' '[:lower:]')"
  value="$(printf "%s" "$value" | sed -E 's/[^a-z0-9]+/_/g; s/^_+//; s/_+$//')"
  if [ -z "$value" ]; then
    value="worktree"
  fi
  printf "%s" "$value"
}

derive_worktree_key_from_database_url() {
  local url="$1"
  local rest hostport host path db
  case "$url" in
    postgresql://* | postgres://*) ;;
    *) return 0 ;;
  esac
  rest="${url#*://}"
  rest="${rest#*@}"
  hostport="${rest%%/*}"
  host="${hostport%%:*}"
  case "$host" in
    127.0.0.1 | localhost | ::1 | "[::1]") ;;
    *) return 0 ;;
  esac
  path="${rest#*/}"
  if [ "$path" = "$rest" ]; then
    return 0
  fi
  db="${path%%\?*}"
  db="${db%%#*}"
  case "$db" in
    lodge_*) sanitize "${db#lodge_}" ;;
  esac
}

is_secret_name() {
  case "$1" in
    LODGE_SECRET_KEY | LODGE_UNO_TOKEN)
      return 0
      ;;
    *)
      return 1
      ;;
  esac
}

redact_url_credentials() {
  local value="$1"
  if [[ "$value" == *"://"*"@"* ]]; then
    value="$(printf "%s" "$value" | sed -E \
      -e 's#(://[^/@:]*):[^/@]*@#\1:<redacted>@#' \
      -e 's#(://)[^/@:]+@#\1<redacted>@#')"
  fi
  printf "%s" "$value"
}

print_export() {
  local name="$1"
  local value="${!name}"
  printf 'export %s=%q\n' "$name" "$value"
}

DEFAULT_WORKTREE_KEY="$(sanitize "$(basename "$ROOT")")"
if [ -z "${LODGE_LOCAL_WORKTREE_KEY+x}" ] \
  && [ -z "${LODGE_LOCAL_STATE_DIR+x}" ] \
  && [ -z "${LODGE_STORAGE_ROOT+x}" ]; then
  DERIVED_WORKTREE_KEY="$(
    derive_worktree_key_from_database_url "${LODGE_DATABASE_URL:-${LODGE_LOCAL_DATABASE_URL:-}}"
  )"
  if [ -z "$DERIVED_WORKTREE_KEY" ] && [ -n "${LODGE_LOCAL_DB_NAME:-}" ]; then
    case "$LODGE_LOCAL_DB_NAME" in
      lodge_*) DERIVED_WORKTREE_KEY="$(sanitize "${LODGE_LOCAL_DB_NAME#lodge_}")" ;;
    esac
  fi
  if [ -n "$DERIVED_WORKTREE_KEY" ]; then
    DEFAULT_WORKTREE_KEY="$DERIVED_WORKTREE_KEY"
  fi
fi

WORKTREE_KEY="${LODGE_LOCAL_WORKTREE_KEY:-$DEFAULT_WORKTREE_KEY}"
DB_NAME="${LODGE_LOCAL_DB_NAME:-${LODGE_WORKSPACE_DB:-lodge_${WORKTREE_KEY}}}"
TEST_DB_NAME="${LODGE_LOCAL_TEST_DB_NAME:-${DB_NAME}_test}"
DB_HOST="${LODGE_LOCAL_DB_HOST:-127.0.0.1}"
DB_PORT="${LODGE_LOCAL_DB_PORT:-5432}"
DB_URL="${LODGE_DATABASE_URL:-${LODGE_LOCAL_DATABASE_URL:-postgresql://${DB_HOST}:${DB_PORT}/${DB_NAME}}}"
TEST_DB_URL="${LODGE_TEST_DATABASE_URL:-${TEST_DATABASE_URL:-postgresql://${DB_HOST}:${DB_PORT}/${TEST_DB_NAME}}}"
REDIS_URL="${LODGE_REDIS_URL:-${LODGE_LOCAL_REDIS_URL:-redis://127.0.0.1:6379/0}}"
WORKER_BROKER_NAMESPACE="${LODGE_WORKER_BROKER_NAMESPACE:-dramatiq_${WORKTREE_KEY}}"
DEV_ROOT="${LODGE_LOCAL_STATE_DIR:-${HOME}/.lodge/dev-local/${WORKTREE_KEY}}"
API_PORT_FOR_CALLBACK="${LODGE_API_PORT:-8000}"

if [ -n "${PYTHONPATH:-}" ]; then
  export PYTHONPATH="${ROOT}:${PYTHONPATH}"
else
  export PYTHONPATH="$ROOT"
fi
export LODGE_DEBUG="${LODGE_DEBUG:-true}"
export LODGE_DATABASE_ECHO="${LODGE_DATABASE_ECHO:-false}"
export LODGE_SECRET_KEY="${LODGE_SECRET_KEY:-dev-stack-fixture-not-for-production-rotate-before-prod}"
export LODGE_COOKIE_SECURE="${LODGE_COOKIE_SECURE:-false}"
# Local development signs in with fixed passwords; the seed generates them otherwise.
export LODGE_SEED_ADMIN_PASSWORD="${LODGE_SEED_ADMIN_PASSWORD:-admin}"
export LODGE_SEED_USER_PASSWORD="${LODGE_SEED_USER_PASSWORD:-password}"
# Migrations run as the schema owner; the app runs as the non-owner runtime role,
# as production does, so row-level security and record admission apply locally.
# The role is created NOLOGIN by debug startup and reached by SET ROLE through
# the connection options. Set LODGE_LOCAL_RUNTIME_ROLE= (empty) to run as owner.
RUNTIME_ROLE="${LODGE_LOCAL_RUNTIME_ROLE-lodge_app}"
OWNER_DB_URL="${LODGE_DATABASE_MIGRATION_URL:-$DB_URL}"
RUNTIME_DB_URL="$DB_URL"
if [ -n "$RUNTIME_ROLE" ] && [ "$RUNTIME_DB_URL" = "$OWNER_DB_URL" ]; then
  case "$RUNTIME_DB_URL" in
    *role%3D*|*role=*) ;;
    *\?*) RUNTIME_DB_URL="${RUNTIME_DB_URL}&options=-c%20role%3D${RUNTIME_ROLE}" ;;
    *) RUNTIME_DB_URL="${RUNTIME_DB_URL}?options=-c%20role%3D${RUNTIME_ROLE}" ;;
  esac
fi
export LODGE_DATABASE_MIGRATION_URL="$OWNER_DB_URL"
export LODGE_DATABASE_URL="$RUNTIME_DB_URL"
export LODGE_TEST_DATABASE_URL="$TEST_DB_URL"
export TEST_DATABASE_URL="${TEST_DATABASE_URL:-$LODGE_TEST_DATABASE_URL}"
export LODGE_PGVECTOR_CONNECTION_STRING="${LODGE_PGVECTOR_CONNECTION_STRING:-$DB_URL}"
export LODGE_REDIS_URL="$REDIS_URL"
export LODGE_WORKER_BROKER_NAMESPACE="$WORKER_BROKER_NAMESPACE"
export LODGE_FRONTEND_URL="${LODGE_FRONTEND_URL:-http://127.0.0.1:5173}"
export LODGE_REALTIME_HOCUSPOCUS_WS_URL="${LODGE_REALTIME_HOCUSPOCUS_WS_URL:-ws://127.0.0.1:1234}"
export LODGE_REALTIME_HOCUSPOCUS_HEALTH_URL="${LODGE_REALTIME_HOCUSPOCUS_HEALTH_URL:-http://127.0.0.1:1234/health}"
export LODGE_UNO_URL="${LODGE_UNO_URL:-http://127.0.0.1:9100}"
export LODGE_UNO_TOKEN="${LODGE_UNO_TOKEN:-localdev-uno-token}"
export LODGE_WOPI_CALLBACK_ORIGIN="${LODGE_WOPI_CALLBACK_ORIGIN:-http://host.docker.internal:${API_PORT_FOR_CALLBACK}}"
export LODGE_COLLABORA_PUBLIC_ORIGIN="${LODGE_COLLABORA_PUBLIC_ORIGIN:-http://127.0.0.1:9980}"
export LODGE_OPENSEARCH_ENABLED="${LODGE_OPENSEARCH_ENABLED:-false}"
export LODGE_OPENSEARCH_URL="${LODGE_OPENSEARCH_URL:-http://127.0.0.1:9200}"
export LODGE_FIRECRAWL_DEFAULT_BASE_URL="${LODGE_FIRECRAWL_DEFAULT_BASE_URL:-http://127.0.0.1:${FIRECRAWL_PORT:-3002}}"
export LODGE_LOCAL_STATE_DIR="$DEV_ROOT"
export LODGE_STORAGE_ROOT="${LODGE_STORAGE_ROOT:-${DEV_ROOT}/data}"
export LODGE_ICEBERG_ENABLED="${LODGE_ICEBERG_ENABLED:-true}"
export LODGE_NEW_TABLE_STORAGE_FORMAT="${LODGE_NEW_TABLE_STORAGE_FORMAT:-iceberg}"
export LODGE_ICEBERG_WAREHOUSE_PREFIX="${LODGE_ICEBERG_WAREHOUSE_PREFIX:-iceberg}"
export LODGE_BACKUP_DIR="${LODGE_BACKUP_DIR:-${DEV_ROOT}/backups}"
export OAUTHLIB_INSECURE_TRANSPORT="${OAUTHLIB_INSECURE_TRANSPORT:-1}"
export UV_PYTHON="${UV_PYTHON:-3.12}"

mkdir -p "$LODGE_STORAGE_ROOT" "$LODGE_BACKUP_DIR"

if [ "${1:-}" = "--print" ]; then
  for name in \
    PYTHONPATH \
    LODGE_DEBUG \
    LODGE_DATABASE_ECHO \
    LODGE_SECRET_KEY \
    LODGE_COOKIE_SECURE \
    LODGE_DATABASE_URL \
    LODGE_DATABASE_MIGRATION_URL \
    LODGE_TEST_DATABASE_URL \
    TEST_DATABASE_URL \
    LODGE_PGVECTOR_CONNECTION_STRING \
    LODGE_REDIS_URL \
    LODGE_WORKER_BROKER_NAMESPACE \
    LODGE_FRONTEND_URL \
    LODGE_REALTIME_HOCUSPOCUS_WS_URL \
    LODGE_REALTIME_HOCUSPOCUS_HEALTH_URL \
    LODGE_UNO_URL \
    LODGE_UNO_TOKEN \
    LODGE_WOPI_CALLBACK_ORIGIN \
    LODGE_COLLABORA_PUBLIC_ORIGIN \
    LODGE_OPENSEARCH_ENABLED \
    LODGE_OPENSEARCH_URL \
    LODGE_FIRECRAWL_DEFAULT_BASE_URL \
    LODGE_LOCAL_STATE_DIR \
    LODGE_STORAGE_ROOT \
    LODGE_ICEBERG_ENABLED \
    LODGE_NEW_TABLE_STORAGE_FORMAT \
    LODGE_ICEBERG_WAREHOUSE_PREFIX \
    LODGE_BACKUP_DIR \
    OAUTHLIB_INSECURE_TRANSPORT \
    UV_PYTHON; do
    print_export "$name"
  done
  exit 0
fi

if [ "$#" -eq 0 ]; then
  cat <<EOF
LODGE_DATABASE_URL=$LODGE_DATABASE_URL
LODGE_DATABASE_MIGRATION_URL=$LODGE_DATABASE_MIGRATION_URL
LODGE_TEST_DATABASE_URL=$LODGE_TEST_DATABASE_URL
LODGE_REDIS_URL=$LODGE_REDIS_URL
LODGE_WORKER_BROKER_NAMESPACE=$LODGE_WORKER_BROKER_NAMESPACE
LODGE_STORAGE_ROOT=$LODGE_STORAGE_ROOT
LODGE_ICEBERG_ENABLED=$LODGE_ICEBERG_ENABLED
LODGE_NEW_TABLE_STORAGE_FORMAT=$LODGE_NEW_TABLE_STORAGE_FORMAT
LODGE_ICEBERG_WAREHOUSE_PREFIX=$LODGE_ICEBERG_WAREHOUSE_PREFIX
LODGE_BACKUP_DIR=$LODGE_BACKUP_DIR
UV_PYTHON=$UV_PYTHON
EOF
  exit 0
fi

if [ "${1:-}" = "--" ]; then
  shift
fi

exec "$@"
