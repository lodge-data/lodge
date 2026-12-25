#!/usr/bin/env bash

# Drain-gated rollout of the two isolated batch-worker Container Apps.
#
# The batch fleet (connectors, asset_graph, entity_resolution,
# ontology_extraction, tabular_materialization queues) runs in Azure Container
# Apps, outside the on-box compose stack this deploy loop converges. The
# GitHub release workflow used to roll it with a blind ``az containerapp
# update`` the moment a release published: every roll SIGTERMed replicas
# mid-job, and materialization has no checkpoint, so an hours-long run
# restarted from zero on each merge.
#
# The fleets share Redis with the box, and their long jobs hold the same
# ``job:active:*`` drain leases the on-box gate waits for (see
# backend/core/ops/drain_lease.py). So the roll moves here, behind that gate:
# once the box has converged, if the fleet runs a different image than the
# box's deployed release, wait for the leases to clear and then update the
# app. There is no ``az`` CLI on the VM; scripts/deploy/containerapp_release_image.py
# does the update over plain ARM REST with the VM's managed identity, which
# holds Microsoft.App/containerApps/write on the app.
#
# Unlike the on-box gate, hitting the wait cap DEFERS the roll instead of
# proceeding: killing a live run is the exact failure this exists to prevent,
# and the fleet staying one release behind for another tick is harmless. A
# crashed lease holder cannot wedge this forever -- leases carry a 90s TTL --
# so only genuinely running work defers the roll, and the next cron tick
# retries. The cap only bounds how long one tick holds the deploy lock and
# the shared admission pause (BATCH_DRAIN_CAP_SECONDS, 1800s): a tick that
# gives up releases the pause before returning, and a tick that dies holding
# it is reclaimed by the pause TTL (backend.core.ops.queue_admission).
#
# The pause is never taken on a hunch. Every lane is inspected first and a
# roll starts only when check-worker-fleet reports a concrete difference
# (image, topology, scale, revision-mode, superseded-revisions,
# no-ready-revision) for at least one lane; the log line names the lane(s)
# and difference(s). Matching image tags alone do not mean converged: a
# LANE_CONFIG change rolls the lane with the same image, and while a long
# materialization run holds its job:active lease every tick will pause the
# fleet for the full cap and give up. That starves the general lane
# (connector syncs, agent goals) for most of that time.
#
# Caller provides REPO, LOG, log(), DEPLOYED_SHA_FILE,
# BATCH_WORKERS_IMAGE_FILE, LODGE_IMAGE_REGISTRY, runtime_service_enabled(),
# active_api_exec(), registry_release_enabled(),
# authenticate_release_registry(), and the deploy-drain.sh lease helpers.

BATCH_DRAIN_CAP_SECONDS=${BATCH_DRAIN_CAP_SECONDS:-1800}
BATCH_DRAIN_POLL_SECONDS=${BATCH_DRAIN_POLL_SECONDS:-15}
source "$REPO/scripts/lib/worker-admission-renewal.sh"

batch_workers_env() {
  sed -n "s/^$1=//p" "$REPO/.env" 2>/dev/null | tail -1
}

batch_worker_admission() {
  active_api_exec python -m backend.core.ops.queue_admission "$1" \
    --fence lodge-batch-workers --token "$2" </dev/null >>"$LOG" 2>&1
}

capture_worker_lane_capacity() {
  local lane=$1 app=$2 output
  output=$(python3 "$REPO/scripts/deploy/containerapp_release_image.py" \
    get-capacity --name "$app" \
    ${rg_args[@]+"${rg_args[@]}"} 2>>"$LOG") || {
    log "WARN: could not capture ${lane} worker capacity; roll deferred"
    return 1
  }
  case "$output" in
    \{*\}) ;;
    *)
      log "WARN: ${lane} worker capacity snapshot was malformed; roll deferred"
      return 1
      ;;
  esac
  printf -v "${lane}_capacity" '%s' "$output"
}

ensure_batch_worker_admission() {
  if check_worker_admission_renewer batch_worker_admission "$1"; then
    return 0
  fi
  stop_worker_admission_renewer
  log "ERROR: worker admission pause ownership or renewal was lost; roll stopped"
  return 1
}

# Every Job template now carries the release. Multi-thread executions keep
# admitting while they have work, so tell executions built from an older
# commit to stop admitting (backend/core/ops/worker_release.py). A failure
# leaves the image file unwritten and the next tick retries.
publish_worker_release() {
  active_api_exec python -m backend.core.ops.worker_release "$1" </dev/null >>"$LOG" 2>&1 || {
    log "WARN: could not publish worker release ${1:0:10}; next tick retries"
    return 1
  }
}

# Sets <lane>_image, <lane>_drift and <lane>_check_rc in the caller's scope
# from one check-worker-fleet call. Stdout line 1 is the live image; line 2
# (rc 3 only) names what differs from the desired lane state: image,
# topology, scale, revision-mode, superseded-revisions, or no-ready-revision.
inspect_worker_lane() {
  local lane=$1 app=$2 output image drift rc=0
  if { [ "$lane" = materialization ] && [ -n "${materialization_job:-}" ]; } \
    || { [ "$lane" = general ] && [ -n "${general_job:-}" ]; } \
    || { [ "$lane" = resolution ] && [ -n "${resolution_job:-}" ]; }; then
    # The Job template was independently converged before entering the fleet
    # gate. Its executions are not revisions to drain or deactivate.
    printf -v "${lane}_image" '%s' "$target_image"
    printf -v "${lane}_drift" '%s' ""
    printf -v "${lane}_check_rc" '%s' 0
    return 0
  fi
  # ``+`` expansion: an empty array must expand to no words under set -u.
  output=$(python3 "$REPO/scripts/deploy/containerapp_release_image.py" \
    check-worker-fleet --name "$app" --lane "$lane" \
    ${rg_args[@]+"${rg_args[@]}"} \
    ${preserve_capacity_args[@]+"${preserve_capacity_args[@]}"} \
    --image "$target_image" 2>>"$LOG") || rc=$?
  image=${output%%$'\n'*}
  drift=${output#"$image"}
  drift=${drift#$'\n'}
  printf -v "${lane}_image" '%s' "$image"
  printf -v "${lane}_drift" '%s' "$drift"
  printf -v "${lane}_check_rc" '%s' "$rc"
}

# Bring the batch workers Container App onto the box's deployed release.
# No-op when every lane is already converged (this runs on every cron tick,
# so the decision is logged once per release); loud on every failure,
# returning 1 so the next tick retries.
converge_batch_workers() (
  registry_release_enabled || return 0
  [ "$(batch_workers_env LODGE_BATCH_WORKERS_ROLLOUT)" = "0" ] && return 0
  local LODGE_WORKER_CODEX_AUTH_FILE rc=0
  LODGE_WORKER_CODEX_AUTH_FILE=$(mktemp) || return 1
  trap 'rm -f "$LODGE_WORKER_CODEX_AUTH_FILE"' EXIT
  chmod 600 "$LODGE_WORKER_CODEX_AUTH_FILE"
  export LODGE_WORKER_CODEX_AUTH_FILE
  # Capture through the active API's normal path, never through shell arguments
  # or deploy logs. The private file also pins one credential across the roll.
  # This runs as the host operator, outside any request principal, so it must
  # not call load_chatgpt_codex_auth (operator-gated for request and job paths;
  # calling it here would defer every rollout). It validates the
  # document's shape itself, importing only codex_auth_path, so it works
  # against whichever API image is active.
  if ! active_api_exec python -c '
import json
from backend.core.llm.chatgpt_codex import codex_auth_path
p = codex_auth_path()
if p.exists():
    text = p.read_text()
    doc = json.loads(text)
    tokens = doc.get("tokens") if isinstance(doc, dict) else None
    if (
        doc.get("auth_mode") != "chatgpt"
        or not isinstance(tokens, dict)
        or not tokens.get("access_token")
        or not tokens.get("refresh_token")
    ):
        raise SystemExit("Codex auth file is not a usable ChatGPT login")
    print(text)
' </dev/null >"$LODGE_WORKER_CODEX_AUTH_FILE" 2>>"$LOG"; then
    rm -f "$LODGE_WORKER_CODEX_AUTH_FILE"
    log "ERROR: could not capture API Codex login; worker rollout deferred"
    return 1
  fi
  _converge_batch_workers || rc=$?
  rm -f "$LODGE_WORKER_CODEX_AUTH_FILE"
  return "$rc"
)

_converge_batch_workers() {

  local general_app general_job materialization_app materialization_job resolution_app resolution_job resource_group deployed_sha target_image
  local general_image materialization_image resolution_image admission_token
  local general_drift materialization_drift resolution_drift
  local general_check_rc materialization_check_rc resolution_check_rc rollback_rc update_rc
  local rg_args=()
  local preserve_capacity_args=()
  local restore_capacity_args=()
  local preserve_capacity_enabled=0
  local general_capacity materialization_capacity resolution_capacity
  local general_capacity_args=() materialization_capacity_args=() resolution_capacity_args=()
  local general_marker materialization_marker resolution_marker
  local materialization_restore=1 resolution_restore=1 general_restore=1
  local preserve_capacity_setting
  preserve_capacity_setting=$(batch_workers_env LODGE_BATCH_WORKERS_PRESERVE_CAPACITY)
  case "$preserve_capacity_setting" in
    ""|0) ;;
    1)
      preserve_capacity_enabled=1
      preserve_capacity_args=(--preserve-capacity)
      ;;
    *)
      log "ERROR: LODGE_BATCH_WORKERS_PRESERVE_CAPACITY must be 0 or 1; roll deferred"
      return 1
      ;;
  esac
  deployed_sha=$(cat "$DEPLOYED_SHA_FILE" 2>/dev/null || true)
  case "$deployed_sha" in
    *[!0-9a-f]*|'') return 0 ;;  # no completed deploy on this host yet
  esac
  target_image="$LODGE_IMAGE_REGISTRY/lodge-backend:$deployed_sha"

  general_app=$(batch_workers_env LODGE_BATCH_WORKERS_APP)
  general_app=${general_app:-lodge-batch-workers}
  materialization_app=$(batch_workers_env LODGE_MATERIALIZATION_WORKERS_APP)
  materialization_app=${materialization_app:-lodge-materialization-workers}
  resolution_app=$(batch_workers_env LODGE_RESOLUTION_WORKERS_APP)
  resolution_app=${resolution_app:-lodge-resolution-workers}
  resource_group=$(batch_workers_env LODGE_BATCH_WORKERS_RESOURCE_GROUP)
  if [ -n "$resource_group" ]; then
    rg_args=(--resource-group "$resource_group")
  fi

  materialization_job=$(batch_workers_env LODGE_MATERIALIZATION_WORKERS_JOB)
  if [ -n "$materialization_job" ]; then
    python3 "$REPO/scripts/deploy/containerapp_job_release.py" \
      --name "$materialization_job" --image "$target_image" \
      ${rg_args[@]+"${rg_args[@]}"} >>"$LOG" 2>&1 || {
      log "ERROR: materialization Job release was not verified; fleet update deferred"
      return 1
    }
    materialization_restore=0
  fi
  resolution_job=$(batch_workers_env LODGE_RESOLUTION_WORKERS_JOB)
  if [ -n "$resolution_job" ]; then
    python3 "$REPO/scripts/deploy/containerapp_job_release.py" \
      --name "$resolution_job" --lane resolution --image "$target_image" \
      ${rg_args[@]+"${rg_args[@]}"} >>"$LOG" 2>&1 || {
      log "ERROR: resolution Job release was not verified; fleet update deferred"
      return 1
    }
    resolution_restore=0
  fi

  general_job=$(batch_workers_env LODGE_GENERAL_WORKERS_JOB)
  if [ -n "$general_job" ]; then
    python3 "$REPO/scripts/deploy/containerapp_job_release.py" \
      --name "$general_job" --lane general --image "$target_image" \
      ${rg_args[@]+"${rg_args[@]}"} >>"$LOG" 2>&1 || {
      log "ERROR: general Job release was not verified; fleet update deferred"
      return 1
    }
    general_restore=0
  fi

  inspect_worker_lane general "$general_app"
  inspect_worker_lane materialization "$materialization_app"
  inspect_worker_lane resolution "$resolution_app"
  if [ "$general_check_rc" -eq 0 ] && [ "$materialization_check_rc" -eq 0 ] \
    && [ "$resolution_check_rc" -eq 0 ]; then
    # Log the no-roll decision once per release, not on every 2-minute tick.
    if [ "$(cat "$BATCH_WORKERS_IMAGE_FILE" 2>/dev/null || true)" != "$target_image" ]; then
      publish_worker_release "$deployed_sha" || return 1
      log "worker apps converged on lodge-backend:${deployed_sha:0:10}; no roll needed"
      echo "$target_image" >"$BATCH_WORKERS_IMAGE_FILE"
    fi
    return 0
  fi
  if { [ "$general_check_rc" -ne 0 ] && [ "$general_check_rc" -ne 3 ]; } || \
     { [ "$materialization_check_rc" -ne 0 ] && [ "$materialization_check_rc" -ne 3 ]; } || \
     { [ "$resolution_check_rc" -ne 0 ] && [ "$resolution_check_rc" -ne 3 ]; }; then
    log "WARN: could not inspect all isolated worker apps; roll deferred"
    return 1
  fi
  if [ "$preserve_capacity_enabled" -eq 1 ]; then
    if [ -z "$general_job" ]; then
      capture_worker_lane_capacity general "$general_app" || return 1
    else
      general_capacity=""
    fi
    if [ -z "$materialization_job" ]; then
      capture_worker_lane_capacity materialization "$materialization_app" || return 1
    else
      materialization_capacity=""
    fi
    if [ -z "$resolution_job" ]; then
      capture_worker_lane_capacity resolution "$resolution_app" || return 1
    else
      resolution_capacity=""
    fi
    general_capacity_args=(--preserve-capacity --capacity-snapshot "$general_capacity")
    materialization_capacity_args=(--preserve-capacity --capacity-snapshot "$materialization_capacity")
    resolution_capacity_args=(--preserve-capacity --capacity-snapshot "$resolution_capacity")
    restore_capacity_args=(--restore-capacity)
    materialization_restore=0
    resolution_restore=0
    general_restore=0
    materialization_marker="$LOG.materialization.patch"
    resolution_marker="$LOG.resolution.patch"
    general_marker="$LOG.general.patch"
    rm -f "$materialization_marker" "$resolution_marker" "$general_marker"
    materialization_capacity_args+=(--patch-marker "$materialization_marker")
    resolution_capacity_args+=(--patch-marker "$resolution_marker")
    general_capacity_args+=(--patch-marker "$general_marker")
  fi
  # Name the lane(s) and difference(s) that make this tick pause the fleet.
  # A converged lane's image can equal the target while another lane still
  # needs a topology change, so images alone never justify the pause.
  local roll_reasons=""
  [ -n "$general_drift" ] && roll_reasons="$roll_reasons general(${general_drift})"
  [ -n "$materialization_drift" ] && roll_reasons="$roll_reasons materialization(${materialization_drift})"
  [ -n "$resolution_drift" ] && roll_reasons="$roll_reasons resolution(${resolution_drift})"
  log "worker apps at general=${general_image##*/}, resolution=${resolution_image##*/}, materialization=${materialization_image##*/}; converging lodge-backend:${deployed_sha:0:10} because of:${roll_reasons}"

  # Never point the fleet at a tag ACR no longer holds (retention keeps ten
  # releases): the app would fail to pull and stall on a dead revision.
  authenticate_release_registry || {
    log "WARN: ACR authentication failed; batch workers roll deferred"
    return 1
  }
  docker manifest inspect "$target_image" >/dev/null 2>&1 || {
    log "WARN: $target_image not found in ACR; batch workers roll deferred"
    return 1
  }

  # Pause admission before inspecting leases. Scanning first left a starvation
  # race under a busy queue: a short message could start between the zero-lease
  # observation and pause acquisition, making every deploy tick release the
  # pause and retry forever. A compliant worker atomically creates its
  # admitted-message lease only when this pause is absent, so after acquisition
  # the active set can only shrink. Existing jobs continue normally while new
  # messages remain durably queued. The owner-scoped renewer keeps the pause
  # alive throughout bounded drain/convergence calls; the TTL recovers it if
  # this process dies.
  admission_token=$(python3 -c 'import uuid; print(uuid.uuid4().hex)')
  batch_worker_admission acquire "$admission_token" || {
    log "batch workers admission pause unavailable; roll deferred"
    return 1
  }
  start_worker_admission_renewer batch_worker_admission "$admission_token"
  # Agent runs (run:active:*) and leases held by on-box containers are not in
  # the fleet, so a fleet roll cannot interrupt them. The fleet's long-job
  # leases and the middleware admission leases must clear before either app
  # can roll. On the cap, release the pause and retry on the next tick.
  if ! poll_drain_leases "$BATCH_DRAIN_CAP_SECONDS" "$BATCH_DRAIN_POLL_SECONDS" \
      "batch workers admission fence" classify_fleet_lease \
      'job:active:*' 'worker:admission:{lodge-batch-workers}:admitted:*'; then
    stop_worker_admission_renewer
    batch_worker_admission release "$admission_token" || true
    log "batch workers roll deferred until admitted work drains; next tick retries"
    return 1
  fi
  ensure_batch_worker_admission "$admission_token" || return 1

  update_rc=0
  if [ -z "$materialization_job" ]; then
    python3 "$REPO/scripts/deploy/containerapp_release_image.py" \
      converge-worker-fleet --name "$materialization_app" --lane materialization \
      --drain-replace \
      ${materialization_capacity_args[@]+"${materialization_capacity_args[@]}"} \
      ${rg_args[@]+"${rg_args[@]}"} --image "$target_image" >>"$LOG" 2>&1 \
      || update_rc=$?
  fi
  if [ -z "$materialization_job" ] && [ "$preserve_capacity_enabled" -eq 1 ] && [ -f "$materialization_marker" ]; then
    materialization_restore=1
  fi
  ensure_batch_worker_admission "$admission_token" || return 1
  if [ "$update_rc" -eq 0 ] && [ -z "$resolution_job" ]; then
    python3 "$REPO/scripts/deploy/containerapp_release_image.py" \
        converge-worker-fleet --name "$resolution_app" --lane resolution \
        --drain-replace \
        ${resolution_capacity_args[@]+"${resolution_capacity_args[@]}"} \
        ${rg_args[@]+"${rg_args[@]}"} --image "$target_image" >>"$LOG" 2>&1 \
        || update_rc=$?
    if [ "$preserve_capacity_enabled" -eq 1 ] && [ -f "$resolution_marker" ]; then
      resolution_restore=1
    fi
    ensure_batch_worker_admission "$admission_token" || return 1
  fi
  if [ "$update_rc" -eq 0 ] && [ -z "$general_job" ]; then
    python3 "$REPO/scripts/deploy/containerapp_release_image.py" \
        converge-worker-fleet --name "$general_app" --lane general \
        --drain-replace \
        ${general_capacity_args[@]+"${general_capacity_args[@]}"} \
        ${rg_args[@]+"${rg_args[@]}"} --image "$target_image" >>"$LOG" 2>&1 \
        || update_rc=$?
    if [ "$preserve_capacity_enabled" -eq 1 ] && [ -f "$general_marker" ]; then
      general_restore=1
    fi
    ensure_batch_worker_admission "$admission_token" || return 1
  fi
  if [ "$update_rc" -ne 0 ]; then
    rollback_rc=0
    if [ "$materialization_restore" -eq 1 ]; then
      python3 "$REPO/scripts/deploy/containerapp_release_image.py" \
          converge-worker-fleet --name "$materialization_app" --lane materialization \
          --drain-replace \
          ${restore_capacity_args[@]+"${restore_capacity_args[@]}"} \
          ${materialization_capacity_args[@]+"${materialization_capacity_args[@]}"} \
          ${rg_args[@]+"${rg_args[@]}"} --image "$materialization_image" >>"$LOG" 2>&1 \
          || rollback_rc=$?
    fi
    ensure_batch_worker_admission "$admission_token" || return 1
    if [ "$resolution_restore" -eq 1 ]; then
      python3 "$REPO/scripts/deploy/containerapp_release_image.py" \
          converge-worker-fleet --name "$resolution_app" --lane resolution \
          --drain-replace \
          ${restore_capacity_args[@]+"${restore_capacity_args[@]}"} \
          ${resolution_capacity_args[@]+"${resolution_capacity_args[@]}"} \
          ${rg_args[@]+"${rg_args[@]}"} --image "$resolution_image" >>"$LOG" 2>&1 \
          || rollback_rc=$?
    fi
    ensure_batch_worker_admission "$admission_token" || return 1
    if [ "$general_restore" -eq 1 ]; then
      python3 "$REPO/scripts/deploy/containerapp_release_image.py" \
          converge-worker-fleet --name "$general_app" --lane general \
          --drain-replace \
          ${restore_capacity_args[@]+"${restore_capacity_args[@]}"} \
          ${general_capacity_args[@]+"${general_capacity_args[@]}"} \
          ${rg_args[@]+"${rg_args[@]}"} --image "$general_image" >>"$LOG" 2>&1 \
          || rollback_rc=$?
    fi
    ensure_batch_worker_admission "$admission_token" || return 1
    if [ "$rollback_rc" -ne 0 ]; then
      # Keeping the fleet paused would not repair anything; release so the
      # queues keep moving on whatever revisions are up, and let the next
      # tick re-inspect every lane and retry from its real state.
      stop_worker_admission_renewer
      batch_worker_admission release "$admission_token" \
        || log "WARN: could not release batch worker admission pause; its TTL will reclaim it"
      log "ERROR: worker update and rollback failed; next tick retries"
      return 1
    fi
  fi
  stop_worker_admission_renewer
  batch_worker_admission release "$admission_token" || {
    log "WARN: could not release batch worker admission pause; its TTL will reclaim it"
    return 1
  }

  if [ "$update_rc" -eq 0 ]; then
    publish_worker_release "$deployed_sha" || return 1
    echo "$target_image" >"$BATCH_WORKERS_IMAGE_FILE"
    log "isolated worker apps rolled to lodge-backend:${deployed_sha:0:10}"
  else
    log "WARN: worker update failed and was rolled back; next tick retries"
    return 1
  fi
}
