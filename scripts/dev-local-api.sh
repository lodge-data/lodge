#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PORT="${PORT:-${LODGE_API_PORT:-}}"

if [ -z "$PORT" ]; then
  PORT="$(python3 - <<'PY'
import socket

with socket.socket() as sock:
    sock.bind(("127.0.0.1", 0))
    print(sock.getsockname()[1])
PY
)"
fi

export LODGE_API_PORT="$PORT"

echo "Starting Lodge API on http://127.0.0.1:${PORT}"
echo "Run './scripts/dev-local-db.sh' first if Postgres is not initialized."
exec "$ROOT/scripts/dev-local-env.sh" -- \
  "$ROOT/scripts/dev-local-backend-runtime.sh" exec \
    uvicorn backend.main:app \
    --host 127.0.0.1 \
    --port "$PORT" \
    --reload \
    --reload-dir "$ROOT/backend" \
    --reload-include "*.py"
