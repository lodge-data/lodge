#!/usr/bin/env bash

# Running API containers of this Compose project, one full id per line.
running_api_container_ids() {
  docker ps -q --no-trunc --filter status=running \
    --filter "label=com.docker.compose.project=$COMPOSE_PROJECT_NAME" \
    --filter label=com.docker.compose.service=api
}

# Every cutover keeps the previous slot warm for rollback, but activation needs
# every running API on the release. Retire the warm slot only when it is the
# sole blocker: each running API off EXPECTED_ID is a warm-slot container, so
# the active slot fully runs the release. Anything else is left for the
# verifier to report, and rollback is kept.
retire_warm_api_slot() {
  local expected_id=$1 active_slot warm_slot warm_names ids blockers
  active_slot=$(active_api_slot)
  [ -n "$active_slot" ] || return 0
  warm_slot=$(other_api_slot "$active_slot")
  warm_names=$(running_slot_container_names "$warm_slot") || return 1
  ids=$(running_api_container_ids) || return 1
  [ -n "$ids" ] || return 0
  # shellcheck disable=SC2086
  blockers=$(docker inspect --format '{{.Name}}|{{.Image}}' $ids 2>>"$LOG" |
    awk -F '|' -v id="$expected_id" '$2 != id { sub(/^\//, "", $1); print $1 }') ||
    return 1
  [ -n "$blockers" ] || return 0
  if grep -vxF -f <(printf '%s\n' "$warm_names") <<<"$blockers" >/dev/null; then
    return 0
  fi
  log "api: retiring warm $warm_slot slot for schema activation; rollback to the previous release ends here"
  remove_slot_containers "$warm_slot"
}

# Prints the content identity of TARGET_IMAGE when it carries RELEASE.
verified_release_image_id() {
  local target_image=$1 release=$2 metadata expected_id revision
  if [ -z "${COMPOSE_PROJECT_NAME:-}" ] ||
      ! metadata=$(docker image inspect --format \
        '{{.Id}} {{index .Config.Labels "org.opencontainers.image.revision"}}' \
        "$target_image" 2>>"$LOG") ||
      ! read -r expected_id revision <<<"$metadata" ||
      [[ ! "$expected_id" =~ ^sha256:[0-9a-f]{64}$ ]] || [ "$revision" != "$release" ]; then
    return 1
  fi
  printf '%s' "$expected_id"
}

# Warm rollback APIs can still execute admitted work after nginx switches slots.
# Inspect content identity, not a mutable tag or the first healthy replica.
schema_api_generations_ready() {
  local expected_id=$1 ids after active container
  local metadata identity name running image project service selected=no ready=yes
  ids=$(running_api_container_ids) || return 1
  active=$(active_api_container) || return 1
  active=$(docker inspect --format '{{.Id}}' "$active" 2>>"$LOG") || return 1
  for container in $ids; do
    if ! metadata=$(docker inspect --format \
          '{{.Id}}|{{.Name}}|{{.State.Running}}|{{.Image}}|{{index .Config.Labels "com.docker.compose.project"}}|{{index .Config.Labels "com.docker.compose.service"}}' \
          "$container" 2>>"$LOG"); then
      log "schema activation waits for API inspection: $container"
      return 1
    fi
    IFS='|' read -r identity name running image project service <<<"$metadata" || return 1
    if [ "$identity" != "$container" ] || [ "$running" != true ] ||
        [ "$image" != "$expected_id" ] || [ "$project" != "$COMPOSE_PROJECT_NAME" ] ||
        [ "$service" != api ]; then
      log "schema activation waits for API generation: $name ($container) image=$image expected=$expected_id running=$running project=$project service=$service"
      ready=no
    fi
    [ "$identity" != "$active" ] || selected=yes
  done
  if [ "$selected" != yes ]; then
    log "schema activation waits for verified active API: $active"
    return 1
  fi
  # The deploy lock serializes normal rollouts; refuse a changing Docker view.
  after=$(running_api_container_ids) || return 1
  if [ "$ids" != "$after" ]; then
    log "schema activation waits for a stable API generation inventory"
    return 1
  fi
  [ "$ready" = yes ]
}

# Activation is retried after a successful serving release and worker convergence.
activate_deployed_schema() {
  local activation_state deployed_sha target_image expected_id job_key worker_job resource_group
  activation_state=$(active_api_exec python -c '
import importlib.util
import runpy
import sys

module = "backend.scripts.ops.migrate_release"
try:
    spec = importlib.util.find_spec(module)
except ModuleNotFoundError:
    spec = None
if spec is None:
    print("runtime-pending")
else:
    sys.argv[0] = module
    runpy.run_module(module, run_name="__main__")
' pending \
    2>>"$LOG") || return 1
  case "$activation_state" in
    ready) return 0 ;;
    runtime-pending) log "schema activation waits for runtime support"; return 0 ;;
    pending) ;;
    *) log "ERROR: schema activation state was not verified"; return 1 ;;
  esac
  if [ -n "${DRAIN_HELD_SERVICES:-}" ]; then
    log "schema activation waits for held services: $DRAIN_HELD_SERVICES"
    return 0
  fi
  deployed_sha=$(cat "$DEPLOYED_SHA_FILE") || return 1
  if [[ ! "$deployed_sha" =~ ^[0-9a-f]{40}$ ]]; then
    log "ERROR: schema activation release identity was not verified"
    return 1
  fi
  if registry_release_enabled; then
    target_image="$LODGE_IMAGE_REGISTRY/lodge-backend:$deployed_sha"
  else
    target_image=$(docker compose config --format json | python3 -c \
      'import json,sys; print(json.load(sys.stdin)["services"]["api"]["image"])') || {
      log "schema activation waits for the configured local API release image"
      return 0
    }
  fi
  if ! expected_id=$(verified_release_image_id "$target_image" "$deployed_sha"); then
    log "schema activation waits for verified API release image: $target_image"
    return 0
  fi
  if registry_release_enabled; then
    if [ "$(cat "$BATCH_WORKERS_IMAGE_FILE" 2>/dev/null || true)" != "$target_image" ]; then
      log "schema activation waits for batch worker convergence"
      return 0
    fi
    resource_group=$(batch_workers_env LODGE_BATCH_WORKERS_RESOURCE_GROUP)
    local -a activation_group_args=()
    [ -z "$resource_group" ] || activation_group_args=(--resource-group "$resource_group")
    for job_key in LODGE_GENERAL_WORKERS_JOB LODGE_RESOLUTION_WORKERS_JOB \
      LODGE_MATERIALIZATION_WORKERS_JOB; do
      worker_job=$(batch_workers_env "$job_key")
      [ -n "$worker_job" ] || continue
      if ! python3 "$REPO/scripts/deploy/containerapp_job_release.py" --name "$worker_job" \
        --image "$target_image" --check-active-executions \
        ${activation_group_args[@]+"${activation_group_args[@]}"} >>"$LOG" 2>&1; then
        log "schema activation waits for verified execution images in $worker_job"
        return 0
      fi
    done
  fi
  # Activation is the point of no return: the old release cannot run against
  # the activated schema, so its warm rollback slot is retired here, last.
  retire_warm_api_slot "$expected_id" || return 0
  schema_api_generations_ready "$expected_id" || return 0
  log "activating schema after runtime convergence"
  active_api_exec python -m backend.scripts.ops.migrate_release activate >>"$LOG" 2>&1 || return 1
  smoke_passes "$SMOKE_SCRIPT" || return 1
  log "schema activation and public smoke passed"
}
