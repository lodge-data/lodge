#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PORT="${PORT:-${LODGE_FRONTEND_PORT:-}}"

if [ -z "$PORT" ]; then
  PORT="$(python3 - <<'PY'
import socket

with socket.socket() as sock:
    sock.bind(("127.0.0.1", 0))
    print(sock.getsockname()[1])
PY
)"
fi

export LODGE_FRONTEND_PORT="$PORT"
export VITE_API_TARGET="${VITE_API_TARGET:-http://127.0.0.1:${LODGE_API_PORT:-8000}}"

if [ ! -d "$ROOT/frontend/node_modules" ]; then
  cat >&2 <<'EOF'
frontend/node_modules is missing.

Install frontend dependencies first:
  cd frontend && npm ci
EOF
  exit 1
fi

cd "$ROOT/frontend"
# LODGE_FRONTEND_MODE=preview builds the production bundle and serves it with
# `vite preview`, behind the same API proxy. Pages then load as they do in
# production, which recordings of the app need: the dev server sends every
# module separately, and over a slow link a large page takes seconds to load.
if [ "${LODGE_FRONTEND_MODE:-dev}" = "preview" ]; then
  echo "Building the Lodge frontend for preview. API target: ${VITE_API_TARGET}"
  npx vite build
  exec npx vite preview --host 127.0.0.1 --port "$PORT" --strictPort
fi
echo "Starting Lodge frontend. API target: ${VITE_API_TARGET}"
exec npm run dev -- --host 127.0.0.1 --port "$PORT"
