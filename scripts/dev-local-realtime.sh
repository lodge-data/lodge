#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PORT="${REALTIME_PORT:-${LODGE_REALTIME_PORT:-}}"

if [ -z "$PORT" ]; then
  PORT="$(python3 - <<'PY'
import socket

with socket.socket() as sock:
    sock.bind(("127.0.0.1", 0))
    print(sock.getsockname()[1])
PY
)"
fi

export REALTIME_PORT="$PORT"
export REALTIME_ADDRESS="${REALTIME_ADDRESS:-127.0.0.1}"
export REALTIME_API_BASE_URL="${REALTIME_API_BASE_URL:-http://127.0.0.1:${LODGE_API_PORT:-8000}}"

if [ ! -d "$ROOT/services/realtime/node_modules" ]; then
  cat >&2 <<'EOF'
services/realtime/node_modules is missing.

Install realtime dependencies first:
  cd services/realtime && npm ci
EOF
  exit 1
fi

echo "Starting Lodge realtime sidecar on ws://127.0.0.1:${REALTIME_PORT}"
cd "$ROOT/services/realtime"
exec npm start
