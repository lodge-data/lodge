#!/usr/bin/env bash

# What each scheduled release run leaves behind for monitoring. Cron discards
# the script's output, so a run that stops before its first log line is
# invisible without this. node-exporter reads the file from the host, and
# LodgeReleaseRunsFailing / LodgeReleaseWaiting (infra/monitoring/alerts.yml)
# page on it.
DEPLOY_STATUS_FILE=${DEPLOY_STATUS_FILE:-/var/lib/lodge-metrics/deploy.prom}

# When the oldest Main commit that is not live yet became releasable, or 0. A
# release that landed since then restarts the clock, so steady merging is not
# mistaken for a stall.
release_waiting_since() {
  local deployed oldest landed
  deployed=$(cat "$DEPLOYED_SHA_FILE" 2>/dev/null) || { echo 0; return 0; }
  oldest=$(git -C "$REPO" log --first-parent --reverse --format=%ct \
    "$deployed..origin/$BRANCH" 2>/dev/null | sed -n 1p)
  [ -n "$oldest" ] || { echo 0; return 0; }
  landed=$(stat -c %Y "$DEPLOYED_SHA_FILE")
  echo $((oldest > landed ? oldest : landed))
}

write_deploy_status() {
  local status=$1 last_success directory temporary
  directory=$(dirname "$DEPLOY_STATUS_FILE")
  mkdir -p "$directory" && chmod 755 "$directory" || return 1
  if [ "$status" -eq 0 ]; then
    last_success=$(date +%s)
  else
    last_success=$(sed -n 's/^lodge_deploy_last_success_timestamp_seconds //p' \
      "$DEPLOY_STATUS_FILE" 2>/dev/null)
  fi
  temporary=$(mktemp "$directory/.deploy.XXXXXX") || return 1
  cat >"$temporary" <<METRICS || return 1
# HELP lodge_deploy_last_success_timestamp_seconds When a scheduled release run last finished without an error.
# TYPE lodge_deploy_last_success_timestamp_seconds gauge
lodge_deploy_last_success_timestamp_seconds ${last_success:-0}
# HELP lodge_deploy_waiting_since_timestamp_seconds When the oldest change that is not live yet started waiting, or 0.
# TYPE lodge_deploy_waiting_since_timestamp_seconds gauge
lodge_deploy_waiting_since_timestamp_seconds $(release_waiting_since)
METRICS
  chmod 644 "$temporary" && mv -f "$temporary" "$DEPLOY_STATUS_FILE"
}

# EXIT trap. Reporting never changes the run's own result.
finish_deploy_run() {
  local status=$1
  trap - EXIT
  set +e
  [ "$status" -eq 0 ] || log "release run stopped with exit code $status; the next tick retries"
  write_deploy_status "$status" || log "could not write $DEPLOY_STATUS_FILE; release alerts are blind"
  exit "$status"
}
