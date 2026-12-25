#!/usr/bin/env bash

# The services this deploy manages that the checked-out release defines.
# RUNTIME_SERVICES is reloaded from Main's tip before Main's release is built,
# so it can name a service the release being converged does not have yet.
# Asking compose for that service failed every tick until the build landed.
deployment_services() {
  local defined svc
  defined=$(docker compose config --services) || return 1
  if [ "${#RUNTIME_SERVICES[@]}" -eq 0 ]; then
    printf '%s\n' "$defined"
    return 0
  fi
  for svc in "${RUNTIME_SERVICES[@]}"; do
    if grep -qxF -- "$svc" <<<"$defined"; then
      printf '%s\n' "$svc"
    fi
  done
}

snapshot_rollback_images() {
  local svc container image_id rollback
  for svc in $(deployment_services); do
    case "$svc" in api|frontend-sync) continue ;; esac
    container=$(docker compose ps --status running -q "$svc" 2>/dev/null | head -1)
    [ -n "$container" ] || continue
    image_id=$(docker inspect --format '{{.Image}}' "$container" 2>/dev/null || true)
    [ -n "$image_id" ] || continue
    rollback="${COMPOSE_PROJECT_NAME}-${svc}:rollback"
    docker tag "$image_id" "$rollback" >/dev/null 2>&1 || true
  done
}

smoke_passes() {
  local script=$1 host=${2:-${LODGE_PUBLIC_HOST:-lodgeplatform.com}} attempt
  for attempt in 1 2 3; do
    if "$script" "$host" >>"$LOG" 2>&1; then
      return 0
    fi
    log "post-deploy smoke attempt ${attempt} failed; retrying"
    sleep 10
  done
  return 1
}

restore_rollback_images() {
  local svc rollback target restored=0
  for svc in $(deployment_services); do
    case "$svc" in api|frontend-sync) continue ;; esac
    rollback="${COMPOSE_PROJECT_NAME}-${svc}:rollback"
    docker image inspect "$rollback" >/dev/null 2>&1 || continue
    target=$(docker compose config --format json | python3 -c \
      "import json,sys; print(json.load(sys.stdin)['services']['$svc']['image'])" \
      2>/dev/null || true)
    [ -n "$target" ] || continue
    if docker tag "$rollback" "$target" >/dev/null 2>&1; then
      restored=$((restored + 1))
    fi
  done
  printf '%s' "$restored"
}
