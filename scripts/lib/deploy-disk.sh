#!/usr/bin/env bash

available_root_disk_gb() {
  df --output=avail -BG / | tail -1 | tr -dc '0-9'
}

ensure_deploy_disk_space() {
  local operation=$1
  local prune_below_gb=$2
  local minimum_gb=$3
  local available_gb

  available_gb=$(available_root_disk_gb)
  if [ -z "$available_gb" ]; then
    log "ABORT: could not determine free disk before ${operation}"
    return 1
  fi

  if [ "$available_gb" -lt "$prune_below_gb" ]; then
    log "low disk before ${operation} (${available_gb}G free); pruning unused images + build cache"
    prune_unused_images
    docker builder prune -af >>"$LOG" 2>&1 || true
    docker buildx prune -af --builder lodge-builder >>"$LOG" 2>&1 || true
    available_gb=$(available_root_disk_gb)
    log "post-prune: ${available_gb:-unknown}G free"
  fi

  DEPLOY_DISK_AVAILABLE_GB=${available_gb:-0}
  if [ -z "$available_gb" ] || [ "$available_gb" -lt "$minimum_gb" ]; then
    log "ABORT: only ${available_gb:-unknown}G free, refusing ${operation} to avoid partial image extraction"
    log "       Current release remains active; Docker volumes were not touched"
    return 1
  fi
}

# Remove every image no container uses, except the ``:rollback`` tags that
# restore_rollback_images needs. ``docker image prune -a`` cannot express that
# exception, so it used to delete the rollback images exactly when disk was
# tight. Runs after every healthy deploy so old releases never pile up; ten
# complete releases stay in the registry for anything older.
prune_unused_images() {
  local keep id ref containers removed=0
  keep=$(
    {
      containers=$(docker ps -aq)
      # shellcheck disable=SC2086 # one argument per container id
      [ -z "$containers" ] || docker inspect --format '{{.Image}}' $containers
      docker images --format '{{.Repository}}:{{.Tag}} {{.ID}}' | awk '$1 ~ /:rollback$/ {print $2}'
    } | sed 's/^sha256://' | cut -c1-12 | sort -u
  )
  while read -r id ref; do
    [ -n "$id" ] || continue
    if printf '%s\n' "$keep" | grep -Fqx "${id:0:12}"; then
      continue
    fi
    if docker rmi "$ref" >>"$LOG" 2>&1; then
      removed=$((removed + 1))
    fi
  done < <(docker images --format '{{.ID}} {{.Repository}}:{{.Tag}}' | sed 's/^sha256://')
  docker image prune -f >>"$LOG" 2>&1 || true
  log "pruned ${removed} unused image tags; kept images in use and :rollback"
}
