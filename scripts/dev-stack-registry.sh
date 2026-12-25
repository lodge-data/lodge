#!/usr/bin/env bash
# Which worktree is currently serving a live dev stack.
#
# Lodge is developed across dozens of worktrees, and a running stack is pinned
# to exactly one of them: uvicorn --reload and vite both watch the files of the
# worktree they were launched from. Change branches in that worktree and the
# running stack silently swaps underneath itself. The API reloads onto whatever
# backend code just landed, against a database that was migrated for the old
# branch, and the frontend serves a module graph that no longer matches. The
# failure surfaces later as a mystery, far from the checkout that caused it.
#
# The per-worktree pid files under ``.tmp/dev-local`` cannot answer this,
# because they live inside the very worktree you are about to change and
# nothing outside it ever reads them. So keep one registry OUTSIDE every
# worktree, and let any worktree ask whether it is the one under load.
#
#   dev-stack-registry.sh register --root /path/to/worktree --ports 8000,5176 --pids 41558,2452
#   dev-stack-registry.sh check    --root /path/to/worktree   # exit 1 if live
#   dev-stack-registry.sh list
#   dev-stack-registry.sh unregister --root /path/to/worktree
#
# A record is live only while at least one of its pids is alive, so a crashed
# or killed stack prunes itself instead of raising false alarms forever.
set -euo pipefail

REGISTRY_DIR="${LODGE_STACK_REGISTRY_DIR:-$HOME/.lodge/dev-stacks}"

usage() {
  cat >&2 <<'EOF'
Usage:
  dev-stack-registry.sh register --root <path> [--ports a,b] [--pids a,b]
  dev-stack-registry.sh unregister --root <path>
  dev-stack-registry.sh check --root <path>
  dev-stack-registry.sh list
EOF
  exit 2
}

# One file per worktree. Hash the path so the filename is stable and safe.
#
# Resolve symlinks first. On macOS /tmp is a symlink to /private/tmp, so the
# path a caller registers and the path ``git rev-parse --show-toplevel`` hands
# the hook can be two spellings of the same directory. Hashing the raw strings
# puts them in different buckets and the hook goes quiet exactly when it should
# speak up.
canonical() {
  (cd "$1" 2>/dev/null && pwd -P) || printf '%s' "$1"
}

record_for() {
  local root key
  root="$(canonical "$1")"
  key="$(printf '%s' "$root" | shasum | cut -c1-16)"
  printf '%s/%s.stack' "$REGISTRY_DIR" "$key"
}

any_pid_alive() {
  local pids="$1" pid
  [ -z "$pids" ] && return 1
  IFS=',' read -ra split <<<"$pids"
  for pid in "${split[@]}"; do
    [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null && return 0
  done
  return 1
}

# Drop records whose processes are all gone. Called before any read so the
# registry cannot accumulate stale entries that would cry wolf.
prune() {
  local file pids
  [ -d "$REGISTRY_DIR" ] || return 0
  for file in "$REGISTRY_DIR"/*.stack; do
    [ -e "$file" ] || continue
    pids="$(sed -n 's/^pids=//p' "$file" 2>/dev/null || true)"
    any_pid_alive "$pids" || rm -f "$file"
  done
}

ROOT=""
PORTS=""
PIDS=""
COMMAND="${1:-}"
[ -n "$COMMAND" ] || usage
shift || true
while [ $# -gt 0 ]; do
  case "$1" in
    --root) ROOT="${2:-}"; shift 2 ;;
    --ports) PORTS="${2:-}"; shift 2 ;;
    --pids) PIDS="${2:-}"; shift 2 ;;
    *) usage ;;
  esac
done

case "$COMMAND" in
  register)
    [ -n "$ROOT" ] || usage
    mkdir -p "$REGISTRY_DIR"
    {
      printf 'root=%s\n' "$(canonical "$ROOT")"
      printf 'ports=%s\n' "$PORTS"
      printf 'pids=%s\n' "$PIDS"
      printf 'branch=%s\n' "$(git -C "$ROOT" rev-parse --abbrev-ref HEAD 2>/dev/null || echo unknown)"
      printf 'started=%s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
    } >"$(record_for "$ROOT")"
    ;;
  unregister)
    [ -n "$ROOT" ] || usage
    rm -f "$(record_for "$ROOT")"
    ;;
  check)
    [ -n "$ROOT" ] || usage
    prune
    file="$(record_for "$ROOT")"
    if [ -e "$file" ]; then
      # Separate -e expressions, not GNU-only \| alternation: BSD sed on
      # macOS accepts that pattern and matches nothing, so the hook would
      # print an empty warning on the platform it exists to protect.
      sed -n -e 's/^root=/  root:   /p' \
             -e 's/^ports=/  ports:  /p' \
             -e 's/^branch=/  branch: /p' "$file"
      exit 1
    fi
    exit 0
    ;;
  list)
    prune
    found=0
    if [ -d "$REGISTRY_DIR" ]; then
      for file in "$REGISTRY_DIR"/*.stack; do
        [ -e "$file" ] || continue
        found=1
        printf -- '--- live stack ---\n'
        cat "$file"
      done
    fi
    [ "$found" -eq 1 ] || echo "no live dev stacks registered"
    ;;
  *) usage ;;
esac
