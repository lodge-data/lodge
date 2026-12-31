#!/usr/bin/env bash

# The application slice leaves 35% of host memory outside its cgroup for
# system services, monitoring, the proxy, Docker, and SSH.
runtime_slice_unit() { printf '%s' /etc/systemd/system/lodge-runtime.slice; }
runtime_cgroup_root() { printf '%s' /sys/fs/cgroup; }
runtime_mem_total_kb() { awk '$1 == "MemTotal:" { print $2; exit }' /proc/meminfo; }
runtime_process_cgroup() { awk -F: '$1 == "0" { print $3; exit }' "/proc/$1/cgroup"; }

runtime_container_is_contained() {
  local id=$1 expected_parent=${2:-lodge-runtime.slice} details pid parent group
  details=$(timeout 5 docker inspect --format '{{.State.Pid}} {{.HostConfig.CgroupParent}}' "$id") || return 1
  read -r pid parent <<<"$details"
  case "$pid" in ''|*[!0-9]*|0) return 1 ;; esac
  [ "${parent:-}" = "$expected_parent" ] || return 1
  group=$(runtime_process_cgroup "$pid") || return 1
  local parent_group=/lodge.slice/lodge-runtime.slice
  if [ "$expected_parent" != lodge-runtime.slice ]; then
    parent_group="$parent_group/$expected_parent"
  fi
  [ "${group%/*}" = "$parent_group" ]
}

runtime_container_has_limit() {
  local id=$1 maximum=$2 details pid memory swap group root actual actual_swap
  details=$(timeout 5 docker inspect --format '{{.State.Pid}} {{.HostConfig.Memory}} {{.HostConfig.MemorySwap}}' "$id") || return 1
  read -r pid memory swap <<<"$details"
  case "$pid:$memory:$swap" in *[!0-9:]*|:*|*::*|*:) return 1 ;; esac
  if [ "$pid" -le 0 ] || [ "$memory" -le 0 ] || [ "$memory" -gt "$maximum" ] \
      || [ "$swap" -ne "$memory" ]; then
    return 1
  fi
  group=$(runtime_process_cgroup "$pid") || return 1
  root=$(runtime_cgroup_root)
  actual=$(cat "$root$group/memory.max") || return 1
  [ "$actual" = "$memory" ] || return 1
  runtime_swap_is_blocked "$root" "$group"
}

# Docker writes a container's memory.swap.max straight to cgroupfs, while its
# systemd scope keeps MemorySwapMax=infinity. Any systemd daemon-reload (apt
# upgrades, the Azure run-command agent) rewrites the scope back to "max".
# The lodge-runtime.slice unit sets MemorySwapMax=0 durably, and a cgroup can
# never swap past an ancestor's limit, so the nearest zero on the path counts.
runtime_swap_is_blocked() {
  local root=$1 group=$2 swap
  while [ -n "$group" ] && [ "$group" != / ]; do
    swap=$(cat "$root$group/memory.swap.max") || return 1
    [ "$swap" = 0 ] && return 0
    group=${group%/*}
  done
  return 1
}

# The most one API replica may use. docker-compose.yml sets the same limit, and
# a replica allowed more than this never takes traffic.
API_MEMORY_LIMIT_BYTES=4294967296

runtime_api_candidates_are_contained() {
  local id
  [ -n "$1" ] || { log "memory: no API candidates to verify"; return 1; }
  for id in $1; do
    if ! runtime_container_is_contained "$id" \
        || ! runtime_container_has_limit "$id" "$API_MEMORY_LIMIT_BYTES"; then
      log "memory: API replica $id is missing an enforced memory or swap limit"
      return 1
    fi
  done
}

held_services_are_contained() {
  local service ids id
  for service in ${DRAIN_HELD_SERVICES:-}; do
    ids=$(timeout 5 docker compose ps --status running -q "$service") || {
      log "memory: cannot inspect held service $service"
      return 1
    }
    if [ -z "$ids" ]; then
      log "memory: held service $service is not running; deferring containment"
      return 1
    fi
    for id in $ids; do
      if ! runtime_container_is_contained "$id"; then
        log "memory: held service $service is outside the runtime slice; waiting for its lease"
        return 1
      fi
    done
  done
}

runtime_services_are_contained() {
  local service ids id parent
  for service in "${RUNTIME_SERVICES[@]}"; do
    case "$service" in api|nginx) continue ;; esac
    ids=$(timeout 5 docker compose ps --status running -q "$service") || {
      log "memory: cannot inspect service $service"
      return 1
    }
    if [ -z "$ids" ]; then
      log "memory: service $service is not running"
      return 1
    fi
    parent=lodge-runtime.slice
    if [ "$service" = snapshotter ]; then parent=lodge-runtime-snapshotter.slice; fi
    for id in $ids; do
      if ! runtime_container_is_contained "$id" "$parent"; then
        log "memory: service $service is outside the runtime slice"
        return 1
      fi
      case "$service" in
        worker) runtime_container_has_limit "$id" 4294967296 || {
          log "memory: worker memory or swap limit is not enforced"; return 1; } ;;
        sandbox-runner) runtime_container_has_limit "$id" 3221225472 || {
          log "memory: sandbox memory or swap limit is not enforced"; return 1; } ;;
      esac
    done
  done
}

# After nginx changes routes, old requests may still be finishing and can
# create a detached run. Require both no inbound requests and no lease owned
# by the old containers before stopping them. A failed inspection defers.
api_replicas_are_quiet() {
  local ids=$1 id details pid host hosts=" " connections leases key value holder
  [ -n "$ids" ] || return 0
  for id in $ids; do
    details=$(timeout 5 docker inspect --format '{{.State.Pid}} {{.Config.Hostname}}' "$id") || return 1
    read -r pid host <<<"$details"
    case "$pid" in ''|*[!0-9]*|0) return 1 ;; esac
    [ -n "$host" ] || return 1
    hosts="$hosts$host "
    connections=$(timeout 5 nsenter -t "$pid" -n ss -Hnt state established '( sport = :8000 )') || return 1
    if [ -n "$connections" ]; then
      log "memory: old API replica $id still has open requests; waiting"
      return 1
    fi
  done
  leases=$(scan_drain_leases 'run:active:*' 'job:active:*') || {
    log "memory: cannot check old API work leases"
    return 1
  }
  while IFS=$'\t' read -r key value; do
    [ -n "$key" ] || continue
    holder=$(lease_holder_host "$value" || true)
    if [ -z "$holder" ] || [[ "$hosts" == *" $holder "* ]]; then
      log "memory: old API work may still be running; waiting"
      return 1
    fi
  done <<<"$leases"
  # No old request may have appeared while leases were being inspected.
  for id in $ids; do
    pid=$(timeout 5 docker inspect --format '{{.State.Pid}}' "$id") || return 1
    case "$pid" in ''|*[!0-9]*|0) return 1 ;; esac
    connections=$(timeout 5 nsenter -t "$pid" -n ss -Hnt state established '( sport = :8000 )') || return 1
    [ -z "$connections" ] || return 1
  done
}

api_slot_is_quiet() {
  local slot=$1 ids
  ids=$(running_slot_container_names "$slot") || return 1
  api_replicas_are_quiet "$ids"
}

retire_uncontained_api_replicas() {
  local candidate_names=$1 old_ids=$2 id legacy="" health
  for id in $old_ids; do
    if ! runtime_container_is_contained "$id"; then legacy="$legacy $id"; fi
  done
  [ -n "$legacy" ] || return 0
  [ -n "$candidate_names" ] || { log "memory: no replacement API replicas to verify"; return 1; }
  for id in $candidate_names; do
    if ! runtime_container_is_contained "$id" \
        || ! runtime_container_has_limit "$id" "$API_MEMORY_LIMIT_BYTES"; then
      log "memory: new API replica $id is outside the runtime slice"
      return 1
    fi
    health=$(timeout 5 docker inspect --format '{{.State.Health.Status}}' "$id") || return 1
    if [ "$health" != healthy ] || ! timeout 5 docker exec "$id" \
        curl -fsS --max-time 2 http://127.0.0.1:8000/healthz/ready >/dev/null 2>&1; then
      log "memory: new API replica $id is not healthy and ready"
      return 1
    fi
  done
  api_replicas_are_quiet "$legacy" || return 1
  log "memory: retiring the uncontained previous API generation after checking the new replicas"
  # shellcheck disable=SC2086 # IDs are generated by Docker and intentionally split.
  timeout 135 docker stop --time 120 $legacy >>"$LOG" 2>&1 || {
    log "memory: could not retire the uncontained previous API generation"
    return 1
  }
}

ensure_runtime_memory_slice() {
  local driver unit tmp group root total limit swap
  driver=$(timeout 5 docker info --format '{{.CgroupDriver}} {{.CgroupVersion}}') || {
    log "memory: cannot inspect Docker cgroup configuration"
    return 1
  }
  if [ "$driver" != "systemd 2" ]; then
    log "memory: runtime containment requires Docker's systemd cgroup v2 driver"
    return 1
  fi
  unit=$(runtime_slice_unit)
  tmp=$(mktemp) || return 1
  cat >"$tmp" <<'SLICE'
[Unit]
Description=Memory containment for the Lodge application runtime

[Slice]
MemoryAccounting=yes
MemoryMax=65%
MemorySwapMax=0
SLICE
  if ! cmp -s "$tmp" "$unit" 2>/dev/null; then
    log "memory: installing the 65% runtime slice with container swap disabled"
    if ! install -m 0644 "$tmp" "$unit" || ! timeout 10 systemctl daemon-reload; then
      rm -f "$tmp"
      log "memory: cannot install the runtime slice"
      return 1
    fi
  fi
  rm -f "$tmp"
  if ! timeout 10 systemctl start lodge-runtime.slice; then
    log "memory: cannot start the runtime slice"
    return 1
  fi
  group=$(timeout 5 systemctl show lodge-runtime.slice -p ControlGroup --value) || {
    log "memory: cannot inspect the runtime slice"
    return 1
  }
  if [ "$group" != /lodge.slice/lodge-runtime.slice ]; then
    log "memory: runtime slice has an unexpected cgroup"
    return 1
  fi
  root=$(runtime_cgroup_root)
  total=$(runtime_mem_total_kb) || { log "memory: cannot read host memory"; return 1; }
  limit=$(cat "$root$group/memory.max") || { log "memory: cannot read memory.max"; return 1; }
  swap=$(cat "$root$group/memory.swap.max") || { log "memory: cannot read memory.swap.max"; return 1; }
  case "$total:$limit:$swap" in
    *[!0-9:]*|:*|*::*|*:) log "memory: runtime cgroup limits are invalid"; return 1 ;;
  esac
  if [ "$total" -le 0 ] || [ "$limit" -le 0 ] || [ "$swap" != 0 ] \
      || [ "$limit" -lt $((total * 1024 * 64 / 100)) ] \
      || [ "$limit" -gt $((total * 1024 * 66 / 100)) ]; then
    log "memory: runtime cgroup memory or swap limit is not enforced"
    return 1
  fi
  ensure_snapshotter_io_slice
}

ensure_snapshotter_io_slice() {
  local name=lodge-runtime-snapshotter.slice unit source group
  unit="$(dirname "$(runtime_slice_unit)")/$name"
  source="$(dirname "${BASH_SOURCE[0]}")/$name"
  if ! cmp -s "$source" "$unit"; then
    install -m 0644 "$source" "$unit" || return 1
  fi
  if [ "$(timeout 5 systemctl show "$name" -p NeedDaemonReload --value)" != no ] ||
      ! timeout 5 systemctl is-active --quiet "$name"; then
    timeout 10 systemctl daemon-reload || return 1
    timeout 10 systemctl start "$name" || return 1
  fi
  group="$(runtime_cgroup_root)/lodge.slice/lodge-runtime.slice/$name"
  if ! grep -Eq '^[0-9]+:[0-9]+ .*rbps=8000000 .*riops=256( |$)' "$group/io.max"; then
    log "snapshotter: kernel disk read limits missing"
    return 1
  fi
}
