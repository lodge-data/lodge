#!/usr/bin/env bash

# Keep an owner-scoped worker rollout pause alive across bounded drain and
# convergence operations. The caller supplies a callback accepting
# ``renew TOKEN``; the backend performs the compare-and-expire atomically.

WORKER_ADMISSION_RENEW_INTERVAL_SECONDS=${WORKER_ADMISSION_RENEW_INTERVAL_SECONDS:-600}
WORKER_ADMISSION_RENEW_MAX_SECONDS=${WORKER_ADMISSION_RENEW_MAX_SECONDS:-21600}
worker_admission_renewer_pid=""

production_worker_admission() {
  local command=$1 token=${2:-} token_args=()
  if [[ -n "$token" ]]; then
    token_args=(--token "$token")
  fi
  # shellcheck disable=SC2154  # deploy.sh defines this before sourcing us.
  ssh -o BatchMode=yes "$production_host" \
    sudo /opt/lodge/scripts/deploy/api-slot.sh exec -- \
    python -m backend.core.ops.queue_admission "$command" \
    --fence lodge-batch-workers ${token_args[@]+"${token_args[@]}"}
}

start_worker_admission_renewer() {
  local callback=$1 token=$2 parent_pid=${BASHPID:-$$}

  (
    local deadline=$((SECONDS + WORKER_ADMISSION_RENEW_MAX_SECONDS)) sleeper_pid=""
    # shellcheck disable=SC2329  # invoked by the signal and EXIT traps below.
    cleanup_worker_admission_sleep() {
      if [[ -n "$sleeper_pid" ]]; then
        kill "$sleeper_pid" 2>/dev/null || true
        wait "$sleeper_pid" 2>/dev/null || true
        sleeper_pid=""
      fi
    }
    trap cleanup_worker_admission_sleep EXIT
    trap 'cleanup_worker_admission_sleep; exit 0' HUP INT TERM
    while (( SECONDS < deadline )); do
      sleep "$WORKER_ADMISSION_RENEW_INTERVAL_SECONDS" &
      sleeper_pid=$!
      wait "$sleeper_pid"
      sleeper_pid=""
      kill -0 "$parent_pid" 2>/dev/null || exit 0
      "$callback" renew "$token" || exit 1
    done
    exit 1
  ) </dev/null >/dev/null 2>&1 &
  worker_admission_renewer_pid=$!
}

check_worker_admission_renewer() {
  local callback=$1 token=$2

  [[ -n "$worker_admission_renewer_pid" ]]
  kill -0 "$worker_admission_renewer_pid" 2>/dev/null
  "$callback" renew "$token"
}

stop_worker_admission_renewer() {
  if [[ -n "$worker_admission_renewer_pid" ]]; then
    kill "$worker_admission_renewer_pid" 2>/dev/null || true
    wait "$worker_admission_renewer_pid" 2>/dev/null || true
    worker_admission_renewer_pid=""
  fi
}
