#!/usr/bin/env bash

# Immutable release-image resolution for Azure production. The caller provides
# REPO, REMOTE, and log(). Self-hosted installs leave LODGE_IMAGE_REGISTRY empty
# and continue using the local-build path in auto_deploy.sh.

registry_release_enabled() {
  [ -n "${LODGE_IMAGE_REGISTRY:-}" ]
}

validate_registry_release_settings() {
  case "${LODGE_IMAGE_REGISTRY:-}" in
    [a-z0-9]*.azurecr.io) ;;
    *)
      log "ABORT: LODGE_IMAGE_REGISTRY must be an Azure Container Registry hostname"
      return 1
      ;;
  esac
  case "${REMOTE:-}" in
    *[!0-9a-f]*|'')
      log "ABORT: release commit is not a hexadecimal git SHA"
      return 1
      ;;
    *) ;;
  esac
  [ "${#REMOTE}" -eq 40 ] || {
    log "ABORT: release commit must be a full 40-character git SHA"
    return 1
  }
}

authenticate_release_registry() {
  python3 "$REPO/scripts/deploy/acr_managed_identity_login.py" \
    "$LODGE_IMAGE_REGISTRY" >>"$LOG" 2>&1
}

release_marker_exists() {
  timeout 15s docker manifest inspect \
    "$LODGE_IMAGE_REGISTRY/lodge-release:$REMOTE" >/dev/null 2>&1
}

ensure_registry_pull_space() {
  # A complete release currently expands to roughly 12 GB across the backend,
  # snapshotter, sandbox, IDE, realtime, UNO, and nginx images. Start reclaiming
  # before extraction is at risk; active and warm-rollback images remain safe
  # because Docker does not prune images referenced by containers. Volumes are
  # deliberately excluded from every cleanup command.
  ensure_deploy_disk_space "registry pull" 20 12
}

pull_release_image() {
  local image=$1
  if command -v ionice >/dev/null 2>&1; then
    ionice -c 2 -n 7 nice -n 10 docker pull "$image" >>"$LOG" 2>&1
  else
    nice -n 10 docker pull "$image" >>"$LOG" 2>&1
  fi
}

prepare_registry_release() {
  validate_registry_release_settings || return 1
  authenticate_release_registry || {
    log "ABORT: managed identity could not authenticate to $LODGE_IMAGE_REGISTRY"
    return 1
  }
  if ! release_marker_exists; then
    log "release ${REMOTE:0:10} is not complete in ACR yet; keeping the current release"
    return 75
  fi
  ensure_registry_pull_space || return 1
  export_registry_release_images

  local variable image
  for variable in $REGISTRY_RELEASE_IMAGE_VARIABLES; do
    image=${!variable}
    log "pulling ${image%%:*} for ${REMOTE:0:10} at low I/O priority"
    pull_release_image "$image" || {
      log "ABORT: failed to pull $image; current release remains active"
      return 1
    }
  done
}

REGISTRY_RELEASE_IMAGE_VARIABLES="LODGE_BACKEND_IMAGE LODGE_NGINX_IMAGE LODGE_APP_IDE_IMAGE
  LODGE_REALTIME_IMAGE LODGE_SANDBOX_RUNNER_IMAGE LODGE_SNAPSHOTTER_IMAGE LODGE_UNO_IMAGE
  LODGE_COLLABORA_IMAGE"

# The release build does not rebuild Collabora: docker/collabora is built and
# pushed only for a deliberate upgrade, then pinned here by digest.
COLLABORA_IMAGE_DIGEST=sha256:b7620b9b7def1fbd114abb1ec6649e546fd318eea1d7781501fdc3e58e3199c8

# Point Compose at REMOTE's immutable images. Every service this host runs
# whose Compose image is built from source needs one: nothing is built here, so
# a local default such as lodge-collabora:local names an image it will never have.
export_registry_release_images() {
  export LODGE_BACKEND_IMAGE="$LODGE_IMAGE_REGISTRY/lodge-backend:$REMOTE"
  export LODGE_NGINX_IMAGE="$LODGE_IMAGE_REGISTRY/lodge-nginx:$REMOTE"
  export LODGE_APP_IDE_IMAGE="$LODGE_IMAGE_REGISTRY/lodge-app-ide:$REMOTE"
  export LODGE_REALTIME_IMAGE="$LODGE_IMAGE_REGISTRY/lodge-realtime:$REMOTE"
  export LODGE_SANDBOX_RUNNER_IMAGE="$LODGE_IMAGE_REGISTRY/lodge-sandbox-runner:$REMOTE"
  export LODGE_SNAPSHOTTER_IMAGE="$LODGE_IMAGE_REGISTRY/lodge-snapshotter:$REMOTE"
  export LODGE_UNO_IMAGE="$LODGE_IMAGE_REGISTRY/lodge-uno:$REMOTE"
  export LODGE_COLLABORA_IMAGE="$LODGE_IMAGE_REGISTRY/lodge-collabora-security@$COLLABORA_IMAGE_DIGEST"
}
