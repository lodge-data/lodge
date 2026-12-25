#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

if ! command -v psql >/dev/null 2>&1; then
  cat >&2 <<'EOF'
psql is required for host-native database setup.

Install Postgres locally, for example:
  brew install postgresql@16
  brew services start postgresql@16
EOF
  exit 127
fi

CALLER_PROVIDED_DATABASE_URL="${LODGE_DATABASE_URL:-}"
CALLER_PROVIDED_TEST_DATABASE_URL="${LODGE_TEST_DATABASE_URL:-${TEST_DATABASE_URL:-}}"
eval "$("$ROOT/scripts/dev-local-env.sh" --print)"

ADMIN_URL="${LODGE_LOCAL_ADMIN_DATABASE_URL:-postgresql://${LODGE_LOCAL_DB_HOST:-127.0.0.1}:${LODGE_LOCAL_DB_PORT:-5432}/postgres}"
ensure_database() {
  local url="$1"
  local label="$2"
  local db_name
  local db_base_url
  local db_url

  db_name="$(printf "%s" "$url" | sed -E 's#^.*/([^/?]+)([?].*)?$#\1#')"
  db_base_url="$(printf "%s" "$url" | sed -E 's#/[^/?]+([?].*)?$##')"
  db_url="${db_base_url}/${db_name}"

  echo "Ensuring ${label} database exists: ${db_name}"
  psql "$ADMIN_URL" -v ON_ERROR_STOP=1 -v dbname="$db_name" <<'SQL'
SELECT 'CREATE DATABASE ' || quote_ident(:'dbname')
WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = :'dbname')\gexec
SQL

  echo "Ensuring required Postgres extensions exist in ${db_name}"
  psql "$db_url" -v ON_ERROR_STOP=1 <<'SQL'
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE EXTENSION IF NOT EXISTS pg_trgm;
SQL
}

if [ -n "${LODGE_LOCAL_DATABASE_URL:-}" ] || [ -n "$CALLER_PROVIDED_DATABASE_URL" ]; then
  echo "Using caller-provided app database: LODGE_DATABASE_URL=$LODGE_DATABASE_URL"
  echo "Create the app database yourself if it does not already exist."
else
  ensure_database "$LODGE_DATABASE_URL" "app"
fi

if [ -n "$CALLER_PROVIDED_TEST_DATABASE_URL" ]; then
  echo "Using caller-provided test database: LODGE_TEST_DATABASE_URL=$LODGE_TEST_DATABASE_URL"
  echo "Create the test database yourself if it does not already exist."
else
  ensure_database "$LODGE_TEST_DATABASE_URL" "test"
fi

cat <<EOF
Local database ready.
LODGE_DATABASE_URL=$LODGE_DATABASE_URL
LODGE_TEST_DATABASE_URL=$LODGE_TEST_DATABASE_URL
EOF
