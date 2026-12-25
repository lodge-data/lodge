#!/usr/bin/env bash

# Explicit API blue/green routing. Candidates run on the live Docker network
# but nginx receives their individual DNS names only after readiness and soak pass.
# The caller provides LOG, log(), COMPOSE_PROJECT_NAME, HEALTH_WAIT_SECONDS,
# smoke_passes(), and the release image through Compose environment variables.
source "$(dirname "${BASH_SOURCE[0]}")/api-staging-safety.sh"

API_SLOT_FILE=${API_SLOT_FILE:-/var/lib/lodge-active-api-slot}
NGINX_RUNTIME_DIR=${LODGE_NGINX_RUNTIME_DIR:-./nginx/runtime}
API_UPSTREAM_FILE=${API_UPSTREAM_FILE:-$NGINX_RUNTIME_DIR/api-upstream.conf}
API_PREVIOUS_UPSTREAM_FILE=${API_PREVIOUS_UPSTREAM_FILE:-$NGINX_RUNTIME_DIR/api-upstream.previous.conf}
API_NETWORK=${LODGE_API_NETWORK:-${COMPOSE_PROJECT_NAME}_edge}
API_METRICS_NETWORK=${LODGE_API_METRICS_NETWORK:-${COMPOSE_PROJECT_NAME}_metrics}
API_NGINX_CONTAINER=${LODGE_NGINX_CONTAINER:-lodge-nginx}
# How nginx decides a replica is down. nginx counts every error and timeout,
# including one slow request's read timeout, as a failure whatever
# proxy_next_upstream says. With max_fails=1, one request that outran the 60 s
# gateway deadline would eject a healthy replica and move its load onto the
# rest. Three failures within 10 s still eject a dead replica: its
# refused or 2 s connect-timed-out requests fail in quick succession, and it is
# retried with one request every 10 s until it answers again. An isolated slow
# request, which the API now cuts off with a 503 before the gateway deadline
# (backend/core/middleware/gateway_db_budget.py), no longer does.
API_UPSTREAM_SERVER_PARAMS='max_fails=3 fail_timeout=10s'
API_CANDIDATE_SOAK_SECONDS=${LODGE_API_CANDIDATE_SOAK_SECONDS:-15}

ensure_blue_green_edge() {
  if [ "$API_NETWORK" != "${COMPOSE_PROJECT_NAME}_edge" ]; then
    log "api: LODGE_API_NETWORK must name ${COMPOSE_PROJECT_NAME}_edge for proxy separation"
    return 1
  fi
  python3 "$(dirname "${BASH_SOURCE[0]}")/../deploy/migrate-edge-network.py" \
    --project "$COMPOSE_PROJECT_NAME" --nginx "$API_NGINX_CONTAINER" \
    --runtime-dir "$NGINX_RUNTIME_DIR" >>"$LOG" 2>&1 || return 1
  mkdir -p "$NGINX_RUNTIME_DIR"
  if [ ! -f "$API_UPSTREAM_FILE" ]; then
    cat >"$API_UPSTREAM_FILE" <<UPSTREAM
upstream lodge_api {
    zone lodge_api 256k;
    server api:8000 resolve $API_UPSTREAM_SERVER_PARAMS;
    keepalive 32;
}
UPSTREAM
    chmod 0644 "$API_UPSTREAM_FILE"
  fi
  local command
  command=$(docker inspect --format '{{json .Config.Cmd}}' "$API_NGINX_CONTAINER" 2>/dev/null || true)
  if printf '%s' "$command" | grep -q '/etc/lodge-nginx/nginx.conf'; then
    reload_api_route
    return
  fi

  # One bootstrap replacement moves the edge from its historical baked config
  # to the stable runtime include. Ordinary releases never recreate it again.
  log "api: bootstrapping nginx runtime routing include"
  docker compose up -d --no-build --no-deps nginx >>"$LOG" 2>&1 || return 1
  local deadline=$(( $(date +%s) + HEALTH_WAIT_SECONDS ))
  until docker exec "$API_NGINX_CONTAINER" \
      nginx -t -c /etc/lodge-nginx/nginx.conf >/dev/null 2>&1; do
    if [ "$(date +%s)" -ge "$deadline" ]; then
      log "api: nginx did not accept the runtime routing include"
      return 1
    fi
    sleep 2
  done
}

validate_api_replica_count() {
  case "$1" in
    ''|*[!0-9]*|0)
      log "api: invalid desired replica count '$1'; refusing blue/green cutover"
      return 1
      ;;
  esac
}

active_api_slot() {
  local value
  value=$(head -1 "$API_SLOT_FILE" 2>/dev/null || true)
  case "$value" in blue|green) printf '%s' "$value" ;; esac
}

# A healthy, else running, replica of the active slot: exec into an exited or
# crash-looping replica fails.
active_api_container() {
  local slot name
  slot=$(active_api_slot)
  if [ -n "$slot" ]; then
    name=$(slot_containers_matching "$slot" --filter status=running --filter health=healthy | head -1)
    [ -n "$name" ] || name=$(running_slot_container_names "$slot" | head -1)
    if [ -n "$name" ]; then
      printf '%s' "$name"
      return 0
    fi
  fi
  docker compose ps --status running -q api | head -1
}

active_api_exec() {
  local container
  container=$(active_api_container)
  [ -n "$container" ] || return 1
  docker exec "$container" "$@"
}

other_api_slot() {
  if [ "$1" = blue ]; then printf '%s' green; else printf '%s' blue; fi
}

slot_container_prefix() {
  printf '%s-api-%s-' "$COMPOSE_PROJECT_NAME" "$1"
}

slot_container_names() {
  local slot=$1 desired=$2 index
  for index in $(seq 1 "$desired"); do
    printf '%s%s\n' "$(slot_container_prefix "$slot")" "$index"
  done
}

# Containers named for SLOT; extra docker ps filters follow the slot.
slot_containers_matching() {
  local slot=$1 prefix name suffix names
  shift
  prefix=$(slot_container_prefix "$slot")
  names=$(docker ps "$@" --filter "name=$prefix" --format '{{.Names}}') || return 1
  for name in $names; do
    case "$name" in "$prefix"*) ;; *) continue ;; esac
    suffix=${name#"$prefix"}
    case "$suffix" in ''|*[!0-9]*) continue ;; esac
    printf '%s\n' "$name"
  done | sort -V
}

# Every container of SLOT in any state, so cleanup also removes exited ones.
existing_slot_container_names() {
  slot_containers_matching "$1" -a
}

# Only running slot containers can serve requests.
running_slot_container_names() {
  slot_containers_matching "$1" --filter status=running
}

# One stop call drains every replica in parallel within a single 120 s grace
# period. The outer bound keeps a hung Docker engine from holding the deploy.
stop_api_containers() {
  timeout 150 docker stop --time 120 "$@" >>"$LOG" 2>&1
}

remove_slot_containers() {
  local slot=$1 names
  names=$(existing_slot_container_names "$slot")
  [ -n "$names" ] || return 0
  log "api: removing inactive ${slot} containers: ${names//$'\n'/ }"
  # shellcheck disable=SC2086 # generated slot names, split on purpose
  stop_api_containers $names || true
  # shellcheck disable=SC2086
  docker rm $names >>"$LOG" 2>&1 || true
}

# The previous generation is kept STOPPED, never running. A running standby
# would double API memory inside the capped runtime slice. At the slice's limit
# every service re-reads its code pages from disk and the API stops answering.
# Stopped containers hold no memory, and rollback restarts them in seconds.
PARK_QUIET_SECONDS=${PARK_QUIET_SECONDS:-300}

# Waits, bounded, for SLOT to finish open requests and leased work when the
# runtime can inspect them (runtime-memory.sh is not loaded by api-slot.sh).
# Only cutover and rollback wait. The deploy tick stops straight away: the
# 120 s graceful stop still drains in-flight requests.
wait_for_quiet_slot() {
  local slot=$1 deadline
  declare -F api_slot_is_quiet >/dev/null || return 0
  deadline=$(( $(date +%s) + PARK_QUIET_SECONDS ))
  until api_slot_is_quiet "$slot"; do
    if [ "$(date +%s)" -ge "$deadline" ]; then
      log "api: ${slot} still busy after ${PARK_QUIET_SECONDS}s; stopping with graceful drain"
      return 0
    fi
    sleep 5
  done
}

park_slot_containers() {
  local slot=$1 names
  names=$(running_slot_container_names "$slot") || return 1
  [ -n "$names" ] || return 0
  log "api: stopping previous ${slot} generation (kept for rollback): ${names//$'\n'/ }"
  # shellcheck disable=SC2086 # generated slot names, split on purpose
  stop_api_containers $names || {
    log "api: could not stop previous ${slot} generation"
    return 1
  }
}

# Self-heal for any path that leaves both slots running (an older deploy
# script, a manual start, an interrupted cutover). Runs every deploy tick.
park_inactive_api_slot() {
  local active_slot
  active_slot=$(active_api_slot)
  [ -n "$active_slot" ] || return 0
  [ -n "$(running_slot_container_names "$active_slot")" ] || {
    log "api: active slot $active_slot has no running containers; leaving the other slot alone"
    return 0
  }
  park_slot_containers "$(other_api_slot "$active_slot")"
}

wait_for_candidate() {
  local name=$1 deadline=$(( $(date +%s) + HEALTH_WAIT_SECONDS ))
  until docker exec "$name" curl -fsS --max-time 2 \
      http://127.0.0.1:8000/healthz/ready >/dev/null 2>&1; do
    if [ "$(date +%s)" -ge "$deadline" ]; then
      log "api: $name failed readiness within ${HEALTH_WAIT_SECONDS}s"
      docker logs --tail 100 "$name" >>"$LOG" 2>&1 || true
      return 1
    fi
    sleep 2
  done
}

start_candidate_slot() {
  local slot=$1 desired=$2 name
  docker network inspect "$API_NETWORK" >/dev/null 2>&1 || {
    log "api: Docker network $API_NETWORK does not exist"
    return 1
  }
  remove_slot_containers "$slot"
  for name in $(slot_container_names "$slot" "$desired"); do
    api_staging_preflight || return 1
    log "api: starting isolated ${slot} candidate $name"
    docker compose run -d --no-deps --name "$name" api >>"$LOG" 2>&1 || return 1
    docker update --restart unless-stopped "$name" >>"$LOG" 2>&1 || return 1
    # Candidates stay invisible to Prometheus until public activation. Their
    # request-path network remains attached for direct readiness checks.
    docker network disconnect "$API_METRICS_NETWORK" "$name" >>"$LOG" 2>&1 || true
    wait_for_candidate "$name" || return 1

    # Named slot containers never own the historical `api` alias on the
    # request network. Nginx follows the selected literal-IP upstream.
    docker network disconnect "$API_NETWORK" "$name" >>"$LOG" 2>&1 || return 1
    docker network connect "$API_NETWORK" "$name" >>"$LOG" 2>&1 || return 1
    wait_for_candidate "$name" || return 1
  done
}

connect_metrics_containers() {
  local name attached aliases primary=yes has_database_alias
  docker network inspect "$API_METRICS_NETWORK" >/dev/null 2>&1 || {
    log "api: metrics network $API_METRICS_NETWORK does not exist"
    return 1
  }
  for name in "$@"; do
    attached=$(docker inspect --format \
      "{{if index .NetworkSettings.Networks \"$API_METRICS_NETWORK\"}}yes{{end}}" \
      "$name" 2>/dev/null || true)
    aliases=$(docker inspect --format \
      "{{with index .NetworkSettings.Networks \"$API_METRICS_NETWORK\"}}{{json .Aliases}}{{end}}" \
      "$name" 2>/dev/null || true)
    has_database_alias=no
    case "$aliases" in *'"api-database-metrics"'*) has_database_alias=yes ;; esac
    # Reconcile the private metrics attachment on upgrades and rollback. The
    # public request network stays attached throughout this operation.
    if [ "$attached" = yes ] && [ "$has_database_alias" != "$primary" ]; then
      docker network disconnect "$API_METRICS_NETWORK" "$name" >>"$LOG" 2>&1 || return 1
      attached=no
    fi
    if [ "$attached" != yes ]; then
      if [ "$primary" = yes ]; then
        docker network connect --alias api --alias api-database-metrics \
          "$API_METRICS_NETWORK" "$name" >>"$LOG" 2>&1 || return 1
      else
        docker network connect --alias api "$API_METRICS_NETWORK" "$name" \
          >>"$LOG" 2>&1 || return 1
      fi
    fi
    primary=no
  done
}

disconnect_metrics_containers() {
  local name attached
  for name in "$@"; do
    attached=$(docker inspect --format \
      "{{if index .NetworkSettings.Networks \"$API_METRICS_NETWORK\"}}yes{{end}}" \
      "$name" 2>/dev/null || true)
    if [ "$attached" = yes ]; then
      docker network disconnect "$API_METRICS_NETWORK" "$name" >>"$LOG" 2>&1 \
        || return 1
    fi
  done
}

soak_candidate_slot() {
  local slot=$1 desired=$2 deadline name
  case "$API_CANDIDATE_SOAK_SECONDS" in
    ''|*[!0-9]*)
      log "api: invalid candidate soak duration '$API_CANDIDATE_SOAK_SECONDS'"
      return 1
      ;;
  esac
  deadline=$(( $(date +%s) + API_CANDIDATE_SOAK_SECONDS ))
  while [ "$(date +%s)" -lt "$deadline" ]; do
    for name in $(slot_container_names "$slot" "$desired"); do
      if ! docker exec "$name" curl -fsS --max-time 2 \
          http://127.0.0.1:8000/healthz/ready >/dev/null 2>&1; then
        log "api: candidate $name failed the readiness soak"
        return 1
      fi
    done
    sleep 1
  done
}

write_containers_upstream() {
  local destination=$1 temporary name address names=''
  shift
  mkdir -p "$NGINX_RUNTIME_DIR"
  temporary=$(mktemp "$NGINX_RUNTIME_DIR/api-upstream.XXXXXX")
  for name in "$@"; do
    case "$name" in
      ''|*[!a-zA-Z0-9_.-]*)
        rm -f "$temporary"
        log "api: unsafe upstream container name"
        return 1
        ;;
    esac
    address=$(docker inspect --format \
      "{{with index .NetworkSettings.Networks \"$API_NETWORK\"}}{{.IPAddress}}{{end}}" \
      "$name")
    case "$address" in
      ''|*[!0-9.]*)
        rm -f "$temporary"
        log "api: could not resolve a safe IPv4 address for $name"
        return 1
        ;;
    esac
    names="${names}${name}"$'\n'
  done
  {
    echo 'upstream lodge_api {'
    echo '    zone lodge_api 256k;'
    echo '    least_conn;'
    while IFS= read -r name; do
      [ -n "$name" ] || continue
      printf '    server %s:8000 resolve %s;\n' "$name" "$API_UPSTREAM_SERVER_PARAMS"
    done <<EOF
$names
EOF
    echo '    keepalive 32;'
    echo '}'
  } >"$temporary"
  chmod 0644 "$temporary"
  mv -f "$temporary" "$destination"
}

write_slot_upstream() {
  local slot=$1 desired=$2 destination=$3 names
  names=$(slot_container_names "$slot" "$desired")
  # shellcheck disable=SC2086
  write_containers_upstream "$destination" $names
}

# Validate, then reload from inside the container. Never signal nginx through
# the Docker API (`docker kill --signal HUP`): dockerd then marks it manually
# stopped and skips an `unless-stopped` container on the next daemon restart,
# which would leave lodge-nginx Exited.
reload_api_route() {
  docker exec "$API_NGINX_CONTAINER" \
    nginx -t -c /etc/lodge-nginx/nginx.conf >>"$LOG" 2>&1 || return 1
  docker exec "$API_NGINX_CONTAINER" \
    nginx -c /etc/lodge-nginx/nginx.conf -s reload >>"$LOG" 2>&1
}

restore_previous_api_route() {
  [ -f "$API_PREVIOUS_UPSTREAM_FILE" ] || return 1
  cp "$API_PREVIOUS_UPSTREAM_FILE" "$API_UPSTREAM_FILE"
  reload_api_route
}

restore_frontend_from_image() {
  local image_id=$1
  [ -n "$image_id" ] || return 1
  docker run --rm --network none --user root \
    -v "${COMPOSE_PROJECT_NAME}_frontend_dist:/frontend-dist" \
    "$image_id" \
    python -m backend.core.ops.sync_frontend_dist \
      /app/static /frontend-dist >>"$LOG" 2>&1
}

# Stage the candidate slot, switch the route, and prove it. Returns 1 when the
# candidate itself failed (start, soak, frontend sync, smoke, metrics) and 2
# when the route could not be switched before the candidate served anything
# (capturing the serving route, writing or reloading nginx): that says nothing
# about the release, so callers need not roll other services back over it.
blue_green_replace_api() {
  local desired=$1 smoke=$2 host=$3 old_slot candidate_slot candidate_names old_ids old_id old_image
  validate_api_replica_count "$desired" || return 1
  api_staging_preflight "$desired" || return 2
  old_slot=$(active_api_slot)
  candidate_slot=$(other_api_slot "${old_slot:-green}")
  if [ "${RUNTIME_MODE:-}" = azure-consumption ] && ! api_slot_is_quiet "$candidate_slot"; then return 2; fi
  if [ -n "$old_slot" ]; then
    for old_id in $(running_slot_container_names "$old_slot"); do
      old_ids="${old_ids:-} $old_id"
    done
  else
    old_ids=$(docker compose ps --status running -q api | tr '\n' ' ')
  fi
  old_id=""
  for old_id in $old_ids; do break; done
  if [ -n "$old_id" ]; then
    old_image=$(docker inspect --format '{{.Image}}' "$old_id" 2>/dev/null || true)
  fi

  if ! start_candidate_slot "$candidate_slot" "$desired" \
      || ! soak_candidate_slot "$candidate_slot" "$desired"; then
    remove_slot_containers "$candidate_slot"
    return 1
  fi
  if [ "${RUNTIME_MODE:-}" = azure-consumption ] \
      && ! runtime_api_candidates_are_contained "$(slot_container_names "$candidate_slot" "$desired")"; then
    remove_slot_containers "$candidate_slot"
    return 1
  fi

  mkdir -p "$NGINX_RUNTIME_DIR"
  if [ -n "$old_ids" ]; then
    # The bootstrap route uses shared Docker DNS. Capture the actual serving
    # generation before the candidate can ever influence rollback.
    # shellcheck disable=SC2086
    if ! write_containers_upstream "$API_PREVIOUS_UPSTREAM_FILE" $old_ids; then
      remove_slot_containers "$candidate_slot"
      return 2
    fi
  elif [ -f "$API_UPSTREAM_FILE" ]; then
    cp "$API_UPSTREAM_FILE" "$API_PREVIOUS_UPSTREAM_FILE"
  fi
  if ! write_slot_upstream "$candidate_slot" "$desired" "$API_UPSTREAM_FILE" \
      || ! reload_api_route; then
    restore_previous_api_route || true
    remove_slot_containers "$candidate_slot"
    return 2
  fi

  log "api: syncing the matching frontend after the route switch"
  if ! docker compose run --rm --no-deps frontend-sync >>"$LOG" 2>&1; then
    log "api: frontend sync failed; restoring previous API and frontend"
    restore_previous_api_route || log "api: CRITICAL: failed to restore previous nginx route"
    restore_frontend_from_image "${old_image:-}" \
      || log "api: CRITICAL: failed to restore previous frontend"
    remove_slot_containers "$candidate_slot"
    return 1
  fi

  if ! smoke_passes "$smoke" "$host"; then
    log "api: public smoke failed after switching to $candidate_slot; restoring previous route"
    restore_previous_api_route || log "api: CRITICAL: failed to restore previous nginx route"
    restore_frontend_from_image "${old_image:-}" \
      || log "api: CRITICAL: failed to restore previous frontend"
    remove_slot_containers "$candidate_slot"
    return 1
  fi

  candidate_names=$(slot_container_names "$candidate_slot" "$desired")
  # shellcheck disable=SC2086
  if ! connect_metrics_containers $candidate_names \
      || ! disconnect_metrics_containers $old_ids; then
    log "api: metrics discovery switch failed; restoring previous generation"
    # shellcheck disable=SC2086
    disconnect_metrics_containers $candidate_names || true
    # shellcheck disable=SC2086
    connect_metrics_containers $old_ids || true
    restore_previous_api_route || log "api: CRITICAL: failed to restore previous nginx route"
    restore_frontend_from_image "${old_image:-}" \
      || log "api: CRITICAL: failed to restore previous frontend"
    remove_slot_containers "$candidate_slot"
    return 1
  fi

  printf '%s\n' "$candidate_slot" >"$API_SLOT_FILE"
  log "api: $candidate_slot is active"
  if [ "${RUNTIME_MODE:-}" = azure-consumption ]; then
    retire_uncontained_api_replicas "$candidate_names" "$old_ids" || return 3
  fi

  # The first blue/green cutover inherits Compose-managed replicas that have
  # no slot name and cannot be targeted on the next release. Drain only that
  # bootstrap generation after the new route is proven. A named previous
  # generation is stopped but kept for rollback until the next deployment
  # reuses its slot or schema activation removes it (retire_warm_api_slot).
  if [ -z "$old_slot" ] && [ -n "$old_ids" ]; then
    # shellcheck disable=SC2086
    docker stop $old_ids >>"$LOG" 2>&1 || true
    # shellcheck disable=SC2086
    docker rm $old_ids >>"$LOG" 2>&1 || true
  elif [ -n "$old_slot" ]; then
    wait_for_quiet_slot "$old_slot"
    park_slot_containers "$old_slot" || return 3
  fi
}

# Starts the stopped rollback generation of SLOT and prints its names once each
# answers readiness. Fails when SLOT has no containers.
start_parked_slot() {
  local slot=$1 names name
  names=$(existing_slot_container_names "$slot") || return 1
  [ -n "$names" ] || return 1
  log "api: starting rollback generation ${slot}: ${names//$'\n'/ }"
  # Starting a running container is a no-op, so one call covers both states.
  # shellcheck disable=SC2086
  docker start $names >>"$LOG" 2>&1 || return 1
  for name in $names; do
    wait_for_candidate "$name" || return 1
  done
  printf '%s\n' "$names"
}

rollback_api_slot() {
  local desired=$1 smoke=$2 host=$3 active_slot target_slot active_names target_names target_id target_image active_id active_image
  validate_api_replica_count "$desired" || return 1
  active_slot=$(active_api_slot)
  [ -n "$active_slot" ] || {
    log "api: no named active slot exists; automatic rollback is unavailable"
    return 1
  }
  target_slot=$(other_api_slot "$active_slot")
  active_names=$(running_slot_container_names "$active_slot")
  [ -n "$active_names" ] || {
    log "api: active slot $active_slot has no containers"
    return 1
  }
  target_names=$(start_parked_slot "$target_slot") || {
    log "api: rollback slot $target_slot is missing or did not become ready"
    park_slot_containers "$target_slot" || true
    return 1
  }
  active_id=${active_names%%$'\n'*}
  active_image=$(docker inspect --format '{{.Image}}' "$active_id")
  target_id=${target_names%%$'\n'*}
  target_image=$(docker inspect --format '{{.Image}}' "$target_id")
  cp "$API_UPSTREAM_FILE" "$API_PREVIOUS_UPSTREAM_FILE"
  # shellcheck disable=SC2086
  write_containers_upstream "$API_UPSTREAM_FILE" $target_names || return 1
  if ! reload_api_route \
      || ! restore_frontend_from_image "$target_image" \
      || ! smoke_passes "$smoke" "$host"; then
    log "api: rollback verification failed; restoring the current generation"
    restore_previous_api_route || log "api: CRITICAL: failed to restore current route"
    restore_frontend_from_image "$active_image" \
      || log "api: CRITICAL: failed to restore current frontend"
    # shellcheck disable=SC2086
    write_containers_upstream "$API_UPSTREAM_FILE" $active_names || true
    reload_api_route || true
    park_slot_containers "$target_slot" || true
    return 1
  fi
  # shellcheck disable=SC2086
  if ! connect_metrics_containers $target_names \
      || ! disconnect_metrics_containers $active_names; then
    log "api: rollback metrics switch failed; restoring the active generation"
    # shellcheck disable=SC2086
    disconnect_metrics_containers $target_names || true
    # shellcheck disable=SC2086
    connect_metrics_containers $active_names || true
    restore_previous_api_route || log "api: CRITICAL: failed to restore current route"
    restore_frontend_from_image "$active_image" \
      || log "api: CRITICAL: failed to restore current frontend"
    park_slot_containers "$target_slot" || true
    return 1
  fi
  printf '%s\n' "$target_slot" >"$API_SLOT_FILE"
  # shellcheck disable=SC2086
  write_containers_upstream "$API_PREVIOUS_UPSTREAM_FILE" $active_names || return 1
  log "api: rolled back from $active_slot to $target_slot"
  wait_for_quiet_slot "$active_slot"
  park_slot_containers "$active_slot" || return 3
}
