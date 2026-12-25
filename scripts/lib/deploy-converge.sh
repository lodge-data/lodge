#!/usr/bin/env bash

select_converge_services() {
  local candidate_services candidate_service target_image target_parent target_id running_id running_image running_parent config
  CONVERGE_SERVICES=()
  WORKER_CONVERGES=0
  candidate_services=$(deployment_services)
  for candidate_service in $candidate_services; do
    case "$candidate_service" in
      api|sandbox-runner|frontend-sync|nginx|db|redis|opensearch|storage-init) continue ;;
    esac
    if drain_holds "$candidate_service"; then
      log "${candidate_service}: held on the previous release for leased work"
      continue
    fi
    if registry_release_enabled; then
      config=$(docker compose config --format json | python3 -c \
        "import json,sys; s=json.load(sys.stdin)['services']['$candidate_service']; print(s['image'], s.get('cgroup_parent', ''))") || return 1
      target_parent=""
      read -r target_image target_parent <<<"$config"
      target_id=$(docker image inspect --format '{{.Id}}' "$target_image" 2>/dev/null) || {
        log "${candidate_service}: image $target_image is not on this host; cannot converge"
        return 1
      }
      running_id=$(docker compose ps --status running -q "$candidate_service" | head -1) || return 1
      running_parent=""
      running_image=""
      if [ -n "$running_id" ]; then
        running_parent=$(docker inspect --format '{{.HostConfig.CgroupParent}}' "$running_id") || return 1
        running_image=$(docker inspect --format '{{.Image}}' "$running_id") || return 1
      fi
      if [ -n "$running_id" ] \
          && [ "$running_image" = "$target_id" ] \
          && [ "$running_parent" = "$target_parent" ]; then
        log "${candidate_service}: image content unchanged; keeping the running container"
        continue
      fi
    fi
    CONVERGE_SERVICES+=("$candidate_service")
    [ "$candidate_service" = worker ] && WORKER_CONVERGES=1
  done
  return 0
}

converge_background_services() {
  refresh_drain_holds "converging background services" || return 1
  select_converge_services || return 1
  if [ "$WORKER_CONVERGES" -eq 1 ]; then
    preconverge_worker "$WORKER_CUTOVER_TIMEOUT_SECONDS" || return 1
  fi
  [ "${#CONVERGE_SERVICES[@]}" -eq 0 ] && return 0
  bounded_compose "$STACK_CUTOVER_TIMEOUT_SECONDS" \
    up -d --no-build --no-deps --wait --wait-timeout "$HEALTH_WAIT_SECONDS" \
    "${CONVERGE_SERVICES[@]}"
}

# Roll converged services back to the previous images, except those running
# leased work that started after they converged (a nightly backup firing
# while the API cutover runs): restarting them would kill it, and they
# already passed their health checks on this release.
restore_background_services() {
  local restored service
  local -a kept=()
  if ! refresh_drain_holds "restoring background services"; then
    log "rollback skipped: cannot clear leased work on ${CONVERGE_SERVICES[*]:-no services};" \
        "they stay on ${REMOTE:0:10} and the next tick retries the deploy"
    return 1
  fi
  for service in "${CONVERGE_SERVICES[@]}"; do
    if drain_holds "$service"; then
      log "${service}: not rolled back; held for leased work"
    else
      kept+=("$service")
    fi
  done
  CONVERGE_SERVICES=("${kept[@]}")
  restored=$(restore_rollback_images)
  [ "${restored:-0}" -gt 0 ] || return 1
  [ "${#CONVERGE_SERVICES[@]}" -eq 0 ] && return 0
  bounded_compose "$STACK_CUTOVER_TIMEOUT_SECONDS" \
    up -d --no-build --no-deps --wait --wait-timeout "$HEALTH_WAIT_SECONDS" \
    "${CONVERGE_SERVICES[@]}"
}

# Blue/green API cutover after the background services converged. A failed
# candidate rolls them back with it. A route switch that failed before the
# candidate served (status 2) says nothing about the release, so they stay on
# it: rolling them back would only converge them again on the next tick's
# retry, restarting the scheduler and worker each time. Caller provides API_REPLICAS, REMOTE and the deploy settings.
cutover_api() {
  local smoke=$1 status=0
  blue_green_replace_api "$API_REPLICAS" "$smoke" \
    "${LODGE_PUBLIC_HOST:-lodgeplatform.com}" || status=$?
  case "$status" in
    0) return 0 ;;
    2)
      log "DEPLOY UNHEALTHY at ${REMOTE:0:10} -- api route switch failed before the candidate" \
          "served; previous route remains active and background services stay on this release"
      ;;
    3)
      log "DEPLOY INCOMPLETE at ${REMOTE:0:10} -- the new API route is active but" \
        "the previous generation could not be retired safely"
      ;;
    *)
      log "DEPLOY UNHEALTHY at ${REMOTE:0:10} -- api candidate failed; previous route remains active"
      restore_background_services >>"$LOG" 2>&1 || true
      ;;
  esac
  return 1
}

# Record which services a deploy of REMOTE left on the previous release.
record_held_services() {
  if [ -n "$DRAIN_HELD_SERVICES" ]; then
    printf '%s %s\n' "$REMOTE" "$DRAIN_HELD_SERVICES" >"$DRAIN_HELD_SERVICES_FILE"
  else
    rm -f "$DRAIN_HELD_SERVICES_FILE"
  fi
}

# Every tick with nothing new to deploy re-gates the services a partial deploy
# held back and converges those whose leases cleared or reached a ceiling.
# Runs only from the deployed checkout, so Compose topology and images come
# from the same release. Caller provides the deploy settings and smoke script.
converge_held_services() {
  local release previous api_status
  [ -s "$DRAIN_HELD_SERVICES_FILE" ] || return 0
  read -r release previous <"$DRAIN_HELD_SERVICES_FILE" || return 0
  [ -n "$previous" ] || return 0
  if [ "$release" != "$DEPLOYED" ]; then
    log "held services ($previous) wait for the next release; they were held by ${release:0:10}"
    return 0
  fi
  # Release selection fast-forwards to Main's tip before it learns the tip has
  # no complete release, which leaves the checkout off the deployed release on
  # every tick until a newer one completes. Held services converge from the
  # deployed release's own source, so return to it rather than wait.
  if [ "$(git rev-parse HEAD)" != "$DEPLOYED" ] &&
    ! git checkout --detach "$DEPLOYED" >>"$LOG" 2>&1; then
    log "held services ($previous) wait; cannot check out ${DEPLOYED:0:10}"
    return 0
  fi
  REMOTE=$DEPLOYED
  registry_release_enabled && export_registry_release_images
  wait_for_deploy_drain || return 0
  [ "$DRAIN_HELD_SERVICES" = "$previous" ] && return 0
  log "converging held services ($previous) onto ${REMOTE:0:10}; still held: ${DRAIN_HELD_SERVICES:-none}"
  snapshot_rollback_images
  if ! converge_background_services; then
    log "DEPLOY UNHEALTHY at ${REMOTE:0:10} -- held service convergence failed; restoring"
    restore_background_services >>"$LOG" 2>&1 || true
    return 1
  fi
  if [[ " $previous " == *" api "* ]] && ! drain_holds api; then
    api_status=0
    blue_green_replace_api "$API_REPLICAS" "$SMOKE_SCRIPT" \
        "${LODGE_PUBLIC_HOST:-lodgeplatform.com}" || api_status=$?
    if [ "$api_status" -ne 0 ]; then
      if [ "$api_status" -eq 3 ]; then
        log "DEPLOY INCOMPLETE at ${REMOTE:0:10} -- held api is on the new route; legacy replicas remain"
      else
        log "DEPLOY UNHEALTHY at ${REMOTE:0:10} -- held api cutover failed; previous route remains active"
      fi
      return 1
    fi
  fi
  record_held_services
}
