#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
eval "$("$ROOT/scripts/dev-local-env.sh" --print)"

RUNTIME_DIR="${LODGE_LOCAL_BACKEND_RUNTIME_DIR:-${LODGE_LOCAL_STATE_DIR}/backend-runtime}"
LOCK_DIR="${RUNTIME_DIR}/prepare.lock"
BUILD_CACHE_DIR="${RUNTIME_DIR}/uv-cache"
REQUIREMENTS_FILE="$ROOT/backend/requirements.txt"
REQUIREMENTS_LOCK_FILE="$ROOT/backend/requirements.lock"
UNSTRUCTURED_WHEEL="$ROOT/backend/vendor/unstructured-0.27.5-py3-none-any.whl"

# The packages under oss/ that requirements.lock lists are installed editable,
# so an edit to their source applies at once. Only their metadata (and so
# their dependencies) is part of what the runtime was built from.
oss_lock_paths() {
  grep -E '^\./oss/' "$REQUIREMENTS_LOCK_FILE" | awk '{print $1}'
}

oss_metadata_hash() {
  oss_lock_paths \
    | sed 's|$|/pyproject.toml|' \
    | (cd "$ROOT" && xargs shasum -a 256) \
    | shasum -a 256 \
    | awk '{print $1}'
}

requirements_hash() {
  {
    shasum -a 256 "$REQUIREMENTS_FILE" | awk '{print $1}'
    shasum -a 256 "$REQUIREMENTS_LOCK_FILE" | awk '{print $1}'
    shasum -a 256 "$UNSTRUCTURED_WHEEL" | awk '{print $1}'
    oss_metadata_hash
  } \
    | shasum -a 256 \
    | awk '{print $1}'
}

RUNTIME_HASH="$(requirements_hash)"
VENV_DIR="${RUNTIME_DIR}/venv-${RUNTIME_HASH}"

runtime_is_current() {
  [ -x "$VENV_DIR/bin/python" ] \
    && "$VENV_DIR/bin/python" -c \
      'import os, certifi; assert os.path.isfile(certifi.where())' >/dev/null 2>&1
}

release_lock() {
  rmdir "$LOCK_DIR" >/dev/null 2>&1 || true
}

cleanup_prepare() {
  if [ "${BUILDING_RUNTIME:-false}" = "true" ] && [ -d "$VENV_DIR" ]; then
    rm -rf "$VENV_DIR"
  fi
  if [ "${BUILDING_RUNTIME:-false}" = "true" ] && [ -d "$BUILD_CACHE_DIR" ]; then
    rm -rf "$BUILD_CACHE_DIR"
  fi
  release_lock
}

prepare_runtime() {
  if runtime_is_current; then
    return
  fi

  mkdir -p "$RUNTIME_DIR"
  local attempts=0
  until mkdir "$LOCK_DIR" >/dev/null 2>&1; do
    attempts=$((attempts + 1))
    if [ "$attempts" -ge 120 ]; then
      echo "Timed out waiting for local backend runtime preparation." >&2
      return 1
    fi
    sleep 0.25
    if runtime_is_current; then
      return
    fi
  done
  BUILDING_RUNTIME="false"
  trap cleanup_prepare EXIT INT TERM

  if runtime_is_current; then
    release_lock
    trap - EXIT INT TERM
    return
  fi

  BUILDING_RUNTIME="true"
  rm -rf "$VENV_DIR"
  rm -rf "$BUILD_CACHE_DIR"
  UV_CACHE_DIR="$BUILD_CACHE_DIR" uv venv --python "${UV_PYTHON:-3.12}" "$VENV_DIR"
  local third_party_lock="$RUNTIME_DIR/requirements.third-party.lock"
  grep -vE '^\./oss/' "$REQUIREMENTS_LOCK_FILE" >"$third_party_lock"
  (cd "$ROOT" && UV_CACHE_DIR="$BUILD_CACHE_DIR" UV_LINK_MODE=copy uv pip sync \
    --python "$VENV_DIR/bin/python" \
    "$third_party_lock")
  rm -f "$third_party_lock"
  local editable_args=()
  local oss_path
  while IFS= read -r oss_path; do
    editable_args+=(-e "$oss_path")
  done < <(oss_lock_paths)
  (cd "$ROOT" && UV_CACHE_DIR="$BUILD_CACHE_DIR" uv pip install \
    --python "$VENV_DIR/bin/python" --no-deps "${editable_args[@]}")
  "$VENV_DIR/bin/python" -c \
    'import os, certifi; assert os.path.isfile(certifi.where())'

  BUILDING_RUNTIME="false"
  rm -rf "$BUILD_CACHE_DIR"
  release_lock
  trap - EXIT INT TERM
}

COMMAND="${1:-exec}"
case "$COMMAND" in
  prepare)
    prepare_runtime
    echo "Local backend runtime ready at $VENV_DIR"
    ;;
  exec)
    shift
    if [ "$#" -eq 0 ]; then
      echo "Usage: $0 exec <command> [args...]" >&2
      exit 2
    fi
    prepare_runtime
    export VIRTUAL_ENV="$VENV_DIR"
    export PATH="$VENV_DIR/bin:$PATH"
    exec "$@"
    ;;
  *)
    echo "Usage: $0 [prepare|exec <command> [args...]]" >&2
    exit 2
    ;;
esac
