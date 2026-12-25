#!/usr/bin/env bash

# The box must retain enough reclaimable memory for a candidate and the host.
# MemAvailable includes reclaimable page cache; MemFree does not.
API_STAGING_MIN_AVAILABLE_KB=4194304

api_staging_available_kb() {
  awk '$1 == "MemAvailable:" { print $2; exit }' /proc/meminfo
}

# Host MemAvailable does not see the runtime slice's own limit. The host
# can have memory to spare while the slice sits at its cap, and every service in
# it then re-reads its code pages from disk until the API stops answering.
# Candidates are staged only when the slice can hold them on top of
# what it already holds, with room left for the services' file working set.
API_STAGING_SLICE=${API_STAGING_SLICE:-/sys/fs/cgroup/lodge.slice/lodge-runtime.slice}
API_STAGING_REPLICA_KB=${API_STAGING_REPLICA_KB:-1048576}       # a warm replica reaches ~0.9 GiB
API_STAGING_FILE_RESERVE_KB=${API_STAGING_FILE_RESERVE_KB:-1572864}  # code and hot files

api_staging_slice_has_room() {
  local replicas=$1 limit anon need
  [ -r "$API_STAGING_SLICE/memory.max" ] || return 0  # no slice on this host
  limit=$(cat "$API_STAGING_SLICE/memory.max") || return 1
  [ "$limit" = max ] && return 0
  anon=$(awk '$1 == "anon" { print $2; exit }' "$API_STAGING_SLICE/memory.stat") || return 1
  case "$limit:$anon" in *[!0-9:]*|:*|*:) return 1 ;; esac
  need=$(( anon / 1024 + replicas * API_STAGING_REPLICA_KB + API_STAGING_FILE_RESERVE_KB ))
  if [ "$need" -gt $(( limit / 1024 )) ]; then
    log "api: runtime slice needs ${need} KiB for ${replicas} more replica(s) but is capped at $(( limit / 1024 )) KiB; deferring candidate staging"
    return 1
  fi
}

# REPLICAS is how many candidates are about to start (default 1).
api_staging_preflight() {
  local replicas=${1:-1} available slot names name prefix suffix status
  available=$(api_staging_available_kb) || {
    log "api: cannot read available host memory; deferring candidate staging"
    return 1
  }
  case "$available" in
    ''|*[!0-9]*)
      log "api: invalid available host memory; deferring candidate staging"
      return 1
      ;;
  esac
  if [ "$available" -lt "$API_STAGING_MIN_AVAILABLE_KB" ]; then
    log "api: ${available} KiB available; need ${API_STAGING_MIN_AVAILABLE_KB} KiB to stage candidates"
    return 1
  fi
  api_staging_slice_has_room "$replicas" || return 1

  slot=$(active_api_slot)
  if [ -e "$API_SLOT_FILE" ] && [ -z "$slot" ]; then
    log "api: active slot is invalid; deferring candidate staging"
    return 1
  fi
  if [ -n "$slot" ]; then
    if [ ! -r "$API_UPSTREAM_FILE" ]; then
      log "api: active route is unavailable; deferring candidate staging"
      return 1
    fi
    names=$(awk '$1 == "server" { sub(/:8000$/, "", $2); print $2 }' "$API_UPSTREAM_FILE")
    if [ -z "$names" ]; then
      log "api: active route has no replicas; deferring candidate staging"
      return 1
    fi
    prefix=$(slot_container_prefix "$slot")
    for name in $names; do
      case "$name" in "$prefix"*) ;; *)
        log "api: active route contains an unexpected replica; deferring candidate staging"
        return 1
        ;;
      esac
      suffix=${name#"$prefix"}
      case "$suffix" in ''|*[!0-9]*)
        log "api: active route contains an invalid replica; deferring candidate staging"
        return 1
        ;;
      esac
    done
  else
    names=$(timeout 5 docker compose ps --status running -q api) || {
      log "api: cannot inspect the serving replicas; deferring candidate staging"
      return 1
    }
    if [ -z "$names" ]; then
      names=$(timeout 5 docker compose ps -a -q api) || {
        log "api: cannot inspect the existing replicas; deferring candidate staging"
        return 1
      }
      if [ -n "$names" ]; then
        log "api: no existing replica is running; deferring candidate staging"
        return 1
      fi
      names=$(timeout 5 docker ps -a --filter "name=${COMPOSE_PROJECT_NAME}-api-" --format '{{.Names}}') || {
        log "api: cannot inspect named replicas; deferring candidate staging"
        return 1
      }
      if [ -n "$names" ]; then
        log "api: named replicas exist without an active slot; deferring candidate staging"
        return 1
      fi
      # A new installation has no serving generation to protect.
      return 0
    fi
  fi

  for name in $names; do
    status=$(timeout 5 docker inspect --format \
      '{{if .State.Health}}{{.State.Health.Status}}{{else}}missing{{end}}' "$name" 2>/dev/null) || {
      log "api: cannot inspect serving replica $name; deferring candidate staging"
      return 1
    }
    if [ "$status" != healthy ] || ! timeout 5 docker exec "$name" \
        curl -fsS --max-time 2 http://127.0.0.1:8000/healthz/ready >/dev/null 2>&1; then
      log "api: serving replica $name is not healthy and ready; deferring candidate staging"
      return 1
    fi
  done
}
