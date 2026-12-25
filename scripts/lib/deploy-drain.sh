#!/usr/bin/env bash

# Drain-lease plumbing shared by the on-box restart gate below and the
# batch-workers rollout gate (scripts/lib/batch-workers-rollout.sh). Redis is
# reached through the compose redis service when one runs locally, otherwise
# through the active api container (azure-consumption mode, external Redis).
#
# Restarting a container kills what runs inside it. Two classes of work
# register themselves so the deploy waits its turn:
#   run:active:*  detached agent turns, which run inside an API replica
#   job:active:*  long worker jobs and every running scheduled task (see
#                 backend/core/ops/drain_lease.py); the value names the
#                 holder's hostname and whether the actor hands its run back
#                 to the queue on SIGTERM (resume=handoff). A scheduled task's
#                 lease stops renewing after its running window (backup_daily:
#                 backup_timeout_seconds + 15 minutes; others 30 minutes), so
#                 a wedged task releases its service within 90 seconds of that.
#
# Work can start after the gate ran: a scheduled task firing during the
# migrations, or during the minutes an API cutover takes before a failed one
# rolls the background services back. refresh_drain_holds re-scans right
# before each container replacement so that work holds its service too.
#
# A lease holds back only the service running it. Every other service, the
# migrations and the API cutover proceed, and the deploy records the release
# with the held services listed in DRAIN_HELD_SERVICES_FILE; each later tick
# converges them once their leases clear. Only a lease without a holder (an
# image from before attribution) can hold the whole deploy, as before.
#
# Holding is bounded by how long the box has been partially deployed, so a
# stream of long jobs cannot keep a release off a service forever:
#   DRAIN_RESUMABLE_AFTER_SECONDS  resumable leases stop holding; SIGTERM hands
#                                  their runs back to the queue
#   DRAIN_FORCE_AFTER_SECONDS      no lease holds; at least the longest leased
#                                  run kind's max_duration (24h), so no single job
#                                  admitted before the deferral outlives it
# Each override is logged per lease.

DRAIN_RESUMABLE_AFTER_SECONDS=${DRAIN_RESUMABLE_AFTER_SECONDS:-3600}
DRAIN_FORCE_AFTER_SECONDS=${DRAIN_FORCE_AFTER_SECONDS:-86400}
DRAIN_DEFERRED_SINCE_FILE=${DRAIN_DEFERRED_SINCE_FILE:-/var/lib/lodge-drain-deferred-since}
DRAIN_HELD_SERVICES_FILE=${DRAIN_HELD_SERVICES_FILE:-/var/lib/lodge-drain-held-services}
DRAIN_HELD_SERVICES=""

# Print "key<TAB>value" for every Redis key matching any pattern: one scan per
# pattern and one read for all values. A key that vanishes between scan and
# read is skipped. Errors must not look like an idle fleet.
scan_drain_leases() {
  local pattern found keys=() values
  if runtime_service_enabled redis; then
    for pattern in "$@"; do
      found=$(docker compose exec -T redis redis-cli --scan --pattern "$pattern" \
        </dev/null 2>/dev/null) || return 1
      [ -n "$found" ] && mapfile -t -O "${#keys[@]}" keys <<<"$found"
    done
    [ "${#keys[@]}" -gt 0 ] || return 0
    values=$(docker compose exec -T redis redis-cli MGET "${keys[@]}" \
      </dev/null 2>/dev/null | tr -d '\000-\011\013-\037') || return 1
    paste <(printf '%s\n' "${keys[@]}") <(printf '%s\n' "$values") | awk -F '\t' '$2 != ""'
    return 0
  fi
  active_api_exec python -c "
import re
import sys
from backend.config import settings
import redis
r = redis.Redis.from_url(settings.redis_url)
for pattern in sys.argv[1:]:
    for key in r.scan_iter(match=pattern):
        value = r.get(key)
        if value is None:
            continue
        value = re.sub(r'[\x00-\x1f\x7f]', ' ', value.decode(errors='replace'))
        print(key.decode(errors='replace') + '\t' + value)
" "$@" </dev/null 2>/dev/null
}

# "hostname service /name" for every running container of this compose
# project, API slot containers included (they carry the compose service label).
local_drain_hosts() {
  local ids
  ids=$(docker ps -q --filter "label=com.docker.compose.project=${COMPOSE_PROJECT_NAME}") \
    || return 1
  [ -n "$ids" ] || return 0
  # shellcheck disable=SC2086  # one id per word
  docker inspect --format \
    '{{.Config.Hostname}} {{index .Config.Labels "com.docker.compose.service"}} {{.Name}}' $ids
}

# Resolve DRAIN_LOCAL_HOSTS once, only when some lease names a holder. The
# API cutover replaces only the warm slot, so work on the active slot's
# containers (DRAIN_ACTIVE_API_PREFIX) survives it and holds nothing.
load_local_drain_hosts() {
  local slot
  [ -n "${DRAIN_LOCAL_HOSTS+set}" ] && return 0
  DRAIN_LOCAL_HOSTS=$(local_drain_hosts) || { unset DRAIN_LOCAL_HOSTS; return 1; }
  slot=$(active_api_slot 2>/dev/null || true)
  DRAIN_ACTIVE_API_PREFIX=${slot:+/$(slot_container_prefix "$slot")}
}

lease_holder_host() {
  [[ " $1 " =~ \ host=([^ ]+)\  ]] && printf '%s' "${BASH_REMATCH[1]}"
}

# "service /name" of the on-box container with this hostname, or nothing.
drain_host_service() {
  awk -v host="$1" '$1 == host { print $2, $3; exit }' <<<"${DRAIN_LOCAL_HOSTS:-}"
}

# On-box gate classifier. Prints "<decision> <service>" for one lease:
#   block    unattributed, so it could belong to any service
#   hold     the service must not restart yet
#   handoff  resumable, and the box has been partial past the resumable ceiling
#   forced   the box has been partial past the force ceiling
# Prints nothing for a lease held off this box or on the active API slot,
# which a deploy cannot touch. Reads DRAIN_DEFERRED_SINCE.
classify_drain_lease() {
  local key=$1 value=$2 host name service="*" deferred_for
  case "$key" in run:active:*) service=api ;; esac
  host=$(lease_holder_host "$value" || true)
  if [ -n "$host" ]; then
    read -r service name <<<"$(drain_host_service "$host")"
    [ -n "$service" ] || return 0
    if [ -n "${DRAIN_ACTIVE_API_PREFIX:-}" ] && [[ "$name" == "$DRAIN_ACTIVE_API_PREFIX"* ]]; then
      return 0
    fi
  fi
  deferred_for=$((EPOCHSECONDS - DRAIN_DEFERRED_SINCE))
  if [ "$deferred_for" -ge "$DRAIN_FORCE_AFTER_SECONDS" ]; then
    echo "forced $service"
  elif [ "$service" != "*" ] && [[ " $value " == *" resume=handoff "* ]] \
      && [ "$deferred_for" -ge "$DRAIN_RESUMABLE_AFTER_SECONDS" ]; then
    echo "handoff $service"
  elif [ "$service" = "*" ]; then
    echo "block"
  else
    echo "hold $service"
  fi
}

# Batch fleet gate classifier: every lease blocks except those held by this
# box's containers, which a fleet roll cannot touch.
classify_fleet_lease() {
  local host
  host=$(lease_holder_host "$2" || true)
  [ -n "$host" ] && [ -n "$(drain_host_service "$host")" ] && return 0
  echo "block"
}

drain_holds() {
  [[ " $DRAIN_HELD_SERVICES " == *" $1 "* ]]
}

# Poll until no lease matching the patterns blocks. Usage:
#   poll_drain_leases CAP_SECONDS POLL_SECONDS LABEL CLASSIFIER PATTERN...
# CLASSIFIER decides per lease (see classify_drain_lease). Sets
# DRAIN_HELD_SERVICES from its "hold" decisions and logs every ceiling
# override. Returns 0 once nothing blocks; a lookup failure or the cap
# returns 1, which defers and never authorizes a restart. LABEL names the
# gated action; holder detail is logged at most once a minute.
poll_drain_leases() {
  local cap_seconds=$1 poll_seconds=$2 label=$3 classifier=$4
  shift 4
  local drain_start last_gate_detail=0 leases key value decision service elapsed
  local -a blocking overrides
  local -A held
  drain_start=$EPOCHSECONDS
  while :; do
    if ! leases=$(scan_drain_leases "$@"); then
      log "ERROR: cannot verify active leases before ${label}; deployment deferred"
      return 1
    fi
    if [[ "$leases" == *host=* ]] && ! load_local_drain_hosts; then
      log "ERROR: cannot map lease holders to containers before ${label}; deployment deferred"
      return 1
    fi
    blocking=() overrides=() held=()
    while IFS=$'\t' read -r key value; do
      [ -n "$key" ] || continue
      read -r decision service <<<"$("$classifier" "$key" "$value")"
      case "$decision" in
        block) blocking+=("${key} (${value})") ;;
        hold) held[$service]=1 ;;
        handoff|forced) overrides+=("${decision}: ${service} restarts through ${key} (${value})") ;;
      esac
    done <<<"$leases"

    if [ "${#blocking[@]}" -eq 0 ]; then
      DRAIN_HELD_SERVICES=$(printf '%s\n' "${!held[@]}" | sort | paste -sd ' ' -)
      for key in "${overrides[@]}"; do log "  drain ${key}"; done
      return 0
    fi
    elapsed=$((EPOCHSECONDS - drain_start))
    if [ "$elapsed" -ge "$cap_seconds" ]; then
      log "drain cap hit with ${#blocking[@]} active lease(s) before ${label}"
      return 1
    fi
    log "waiting on ${#blocking[@]} active lease(s) before ${label}" \
        "(${elapsed}s/${cap_seconds}s)"
    if [ $((EPOCHSECONDS - last_gate_detail)) -ge 60 ]; then
      last_gate_detail=$EPOCHSECONDS
      printf '%s\n' "${blocking[@]}" | head -10 | while read -r key; do
        log "  gate held by: ${key}"
      done
    fi
    sleep "$poll_seconds"
  done
}

# Start the partial-deploy clock if it is not running; a failed write is loud
# because it silently disables both ceilings.
start_drain_deferral_clock() {
  [ -s "$DRAIN_DEFERRED_SINCE_FILE" ] && return 0
  echo "$DRAIN_DEFERRED_SINCE" >"$DRAIN_DEFERRED_SINCE_FILE" 2>/dev/null \
    || log "WARN: cannot record drain deferral in $DRAIN_DEFERRED_SINCE_FILE; ceilings will not advance"
}

load_drain_deferral_clock() {
  DRAIN_DEFERRED_SINCE=$(cat "$DRAIN_DEFERRED_SINCE_FILE" 2>/dev/null || true)
  case "$DRAIN_DEFERRED_SINCE" in ''|*[!0-9]*) DRAIN_DEFERRED_SINCE=$EPOCHSECONDS ;; esac
}

# On-box restart gate. Sets DRAIN_HELD_SERVICES to the services running
# leased work and returns 0 so everything else restarts. Waits up to
# DRAIN_CAP_SECONDS, then returns 1 to defer the whole deploy, only while an
# unattributed lease could belong to any service. Lookup failure returns 1.
wait_for_deploy_drain() {
  load_drain_deferral_clock
  if ! poll_drain_leases "$DRAIN_CAP_SECONDS" "$DRAIN_POLL_SECONDS" restart \
      classify_drain_lease 'job:active:*' 'run:active:*'; then
    start_drain_deferral_clock
    log "deployment deferred; previous release kept for" \
        "$((EPOCHSECONDS - DRAIN_DEFERRED_SINCE))s (forced at ${DRAIN_FORCE_AFTER_SECONDS}s)"
    return 1
  fi
  if [ -z "$DRAIN_HELD_SERVICES" ]; then
    rm -f "$DRAIN_DEFERRED_SINCE_FILE" 2>/dev/null || true
    return 0
  fi
  start_drain_deferral_clock
  log "drain: holding ${DRAIN_HELD_SERVICES} on the previous release for leased work" \
      "(partial for $((EPOCHSECONDS - DRAIN_DEFERRED_SINCE))s; resumable handoff at" \
      "${DRAIN_RESUMABLE_AFTER_SECONDS}s, forced at ${DRAIN_FORCE_AFTER_SECONDS}s);" \
      "every other service restarts"
}

# Re-gate immediately before replacing containers. Holds only grow: a service
# held earlier in this deploy stays held. Container hostnames are re-read
# because the deploy may have recreated containers since the last scan. A
# lookup failure or an unattributed lease returns 1 without waiting; the
# caller must then replace nothing it could not clear. LABEL names the action.
refresh_drain_holds() {
  local previous=$DRAIN_HELD_SERVICES
  unset DRAIN_LOCAL_HOSTS
  [ -n "${DRAIN_DEFERRED_SINCE:-}" ] || load_drain_deferral_clock
  if ! poll_drain_leases 0 0 "$1" classify_drain_lease 'job:active:*' 'run:active:*'; then
    DRAIN_HELD_SERVICES=$previous
    return 1
  fi
  # shellcheck disable=SC2086  # one service per word
  DRAIN_HELD_SERVICES=$(printf '%s\n' $previous $DRAIN_HELD_SERVICES | sort -u | paste -sd ' ' -)
  if [ "$DRAIN_HELD_SERVICES" != "$previous" ]; then
    start_drain_deferral_clock
    log "drain: holding ${DRAIN_HELD_SERVICES} for leased work found before ${1}"
  fi
}
