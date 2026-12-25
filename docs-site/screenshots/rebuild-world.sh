#!/usr/bin/env bash
# Rebuild the documentation course world from an empty database, seed it, then
# stage the scenes the lessons show.
#
# Usage (from the repository root):
#   docs-site/screenshots/rebuild-world.sh
#
# Port and Redis settings come from the environment, so run it with the same
# LODGE_API_PORT, LODGE_FRONTEND_PORT, LODGE_REALTIME_PORT, FIRECRAWL_PORT and
# LODGE_LOCAL_REDIS_URL the stack uses. The database is this worktree's own
# local database. Its name must start with lodge_ and its host must be local;
# anything else is refused before it is dropped.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"

# shellcheck source=course-env.sh
. "$ROOT/docs-site/screenshots/course-env.sh"

# Read the database location in a subshell. Exporting it here would make
# dev-local-db.sh treat it as caller-provided and skip creating the database.
# (dev-local-stack.sh exports it before calling dev-local-db.sh, which is why
# the database is recreated here directly rather than by "up".)
DB_URL="$(eval "$("$ROOT/scripts/dev-local-env.sh" --print)" && printf "%s" "$LODGE_DATABASE_MIGRATION_URL")"
DB_NAME="$(printf "%s" "$DB_URL" | sed -E 's#^.*/([^/?]+)([?].*)?$#\1#')"
DB_HOST="$(printf "%s" "$DB_URL" | sed -E 's#^[a-z+]+://([^@/]*@)?([^:/?]+).*$#\2#')"
DB_PORT="$(printf "%s" "$DB_URL" | sed -nE 's#^[a-z+]+://([^@/]*@)?[^:/?]+:([0-9]+)/.*$#\2#p')"
# The admin connection targets the same server as the database it drops.
ADMIN_URL="postgresql://${DB_HOST}:${DB_PORT:-5432}/postgres"

case "$DB_HOST" in
  127.0.0.1 | localhost) ;;
  *) echo "Refusing to rebuild a database on host $DB_HOST" >&2; exit 1 ;;
esac
# The name is interpolated into DROP DATABASE, so allow only plain names.
if ! printf "%s" "$DB_NAME" | grep -Eq '^lodge_[a-z0-9_]+$'; then
  echo "Refusing to rebuild database $DB_NAME: expected lodge_ followed by lowercase letters, digits or _" >&2
  exit 1
fi

"$ROOT/scripts/dev-local-stack.sh" down
echo "Dropping $DB_NAME"
psql "$ADMIN_URL" -v ON_ERROR_STOP=1 -qc "DROP DATABASE IF EXISTS \"$DB_NAME\" WITH (FORCE)"

# dev-local-db.sh recreates the database with its extensions. "up" migrates
# it, provisions the runtime role, runs the base seed and starts the API, which
# the capture needs, so wait for the API to answer.
"$ROOT/scripts/dev-local-db.sh"
"$ROOT/scripts/dev-local-stack.sh" up
API_HEALTH_URL="http://127.0.0.1:${LODGE_API_PORT:-8000}/healthz/live"
for _ in $(seq 1 90); do
  curl -sf "$API_HEALTH_URL" >/dev/null && break
  sleep 2
done
curl -sf "$API_HEALTH_URL" >/dev/null || { echo "The API never became healthy at $API_HEALTH_URL" >&2; exit 1; }

"$ROOT/scripts/dev-local-env.sh" -- "$ROOT/scripts/dev-local-backend-runtime.sh" exec \
  python "$ROOT/docs-site/screenshots/seed_world.py"

# Stage the scenes later lessons show: Theo's branch, the action waiting for
# approval, the pipeline, the AI's decision card and its drafted access change.
python3 "$ROOT/docs-site/screenshots/stage_scenes.py" --api "http://127.0.0.1:${LODGE_API_PORT:-8000}"
