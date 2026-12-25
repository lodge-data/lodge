#!/usr/bin/env bash

# Bound Docker Compose operations whose internal --wait-timeout does not cover
# container replacement. The caller provides LOG and log().

bounded_compose() {
  local timeout_seconds=$1
  shift
  "${TIMEOUT_BIN:-timeout}" --signal=TERM --kill-after=15s \
    "${timeout_seconds}s" docker compose "$@" >>"$LOG" 2>&1
}

# Zero-downtime replacement for a service whose compose definition has NO
# container_name (a fixed name forbids extra replicas — if the service still
# has one, the scale-up below fails and the deploy aborts loudly with the
# old containers serving).
#
#   1. Start `desired` new replicas; --no-recreate keeps the old containers
#      serving on their old image while the new ones boot from :latest.
#   2. --wait health-gates the new replicas (the old ones are already
#      healthy).
#   3. Only then stop every old container. `docker stop` honors the stop
#      timeout baked in at creation (stop_grace_period), so in-flight work
#      drains while the new replicas serve.
#
# On failure the new replica is removed and the OLD container keeps serving —
# a bad image can't take the service down, it just fails the deploy.
# Why clients never see the swap (nginx DNS retry for api, Unix-socket
# rebind for sandbox-runner): docs/operations/zero-downtime-deploys.md section 5.
#
# Caller provides HEALTH_WAIT_SECONDS (plus LOG and log() for bounded_compose).
rolling_replace() {
  local svc=$1
  local timeout_seconds=$2
  # Desired steady-state replica count (default 1). Must be a positive
  # integer: it reaches bash arithmetic and a bad value could otherwise
  # retire the old containers without starting replacements.
  local desired=${3:-1}
  case "$desired" in
    ''|*[!0-9]*|0)
      log "${svc}: invalid desired replica count '${desired}'; refusing to roll"
      return 1
      ;;
  esac
  local old_ids old_count id all_ids new_ids new_count

  old_ids=$(docker compose ps --status running -q "$svc" | tr '\n' ' ')
  old_count=$(echo "$old_ids" | wc -w | tr -d ' ')

  if [ "$old_count" -eq 0 ]; then
    # Nothing running (first boot or the service is already down): a plain
    # health-gated converge is the best available.
    bounded_compose "$timeout_seconds" \
      up -d --no-build --no-deps --wait --wait-timeout "$HEALTH_WAIT_SECONDS" "$svc"
    return
  fi

  if ! bounded_compose "$timeout_seconds" \
      up -d --no-build --no-deps --no-recreate \
      --scale "${svc}=$((old_count + desired))" \
      --wait --wait-timeout "$HEALTH_WAIT_SECONDS" "$svc"; then
    log "${svc}: replacement replica failed to become healthy;" \
        "removing it (the previous container keeps serving)"
    all_ids=$(docker compose ps -aq "$svc")
    new_ids=""
    for id in $all_ids; do
      case " $old_ids " in
        *" $id "*) ;;
        *) new_ids="$new_ids $id" ;;
      esac
    done
    if [ -n "$new_ids" ]; then
      # shellcheck disable=SC2086  # word-splitting the id list is intended
      docker rm -f $new_ids >>"$LOG" 2>&1 || true
    fi
    return 1
  fi

  # Never retire the old containers on faith: require the new replicas to be
  # observably running first, so no input or compose quirk can scale the
  # service to zero.
  all_ids=$(docker compose ps --status running -q "$svc")
  new_ids=""
  for id in $all_ids; do
    case " $old_ids " in
      *" $id "*) ;;
      *) new_ids="$new_ids $id" ;;
    esac
  done
  new_count=$(echo "$new_ids" | wc -w | tr -d ' ')
  if [ "$new_count" -lt "$desired" ]; then
    log "${svc}: only ${new_count}/${desired} new replica(s) running after a" \
        "'successful' scale-up; refusing to retire the old containers"
    return 1
  fi

  log "${svc}: ${new_count} new replica(s) healthy; draining and retiring ${old_count} previous container(s)"
  # One invocation for all ids: `docker stop` drains multiple containers
  # concurrently, so recovering from a stray extra replica does not stack
  # stop_grace_period windows serially.
  # shellcheck disable=SC2086  # word-splitting the id list is intended
  docker stop $old_ids >>"$LOG" 2>&1 || true
  # shellcheck disable=SC2086
  docker rm $old_ids >>"$LOG" 2>&1 || true
}

preconverge_worker() {
  local timeout_seconds=$1
  local running_worker
  local first_status

  running_worker=$(docker compose ps --status running -q worker)
  if [ -z "$running_worker" ]; then
    return 0
  fi

  if bounded_compose "$timeout_seconds" \
      up -d --no-build --no-deps worker; then
    return 0
  else
    first_status=$?
  fi

  if [ "$first_status" -ne 124 ]; then
    log "worker pre-cutover failed with status ${first_status}; refusing forced recovery"
    return "$first_status"
  fi

  log "worker replacement exceeded ${timeout_seconds}s; forcing only the drained worker"
  docker compose kill worker >>"$LOG" 2>&1
  log "retrying worker replacement after forced stop"
  bounded_compose "$timeout_seconds" \
    up -d --no-build --no-deps worker
}
