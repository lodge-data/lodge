#!/usr/bin/env bash

# The Compose environment every production tool that touches the app stack
# runs under: scripts/deploy/auto_deploy.sh, scripts/deploy/api-slot.sh and
# scripts/nginx/nginx-replace.sh. A tool that derives it differently can recreate a
# container with another image, the wrong mounts, or without the external
# data-plane overlay. The caller sets REPO and runs from the checkout.

# shellcheck disable=SC2034 # read by the callers and acquire_deploy_lock
LOCK=${LODGE_DEPLOY_LOCK:-/var/lock/lodge-auto-deploy.lock}

# Read a deployment-only value without sourcing the Compose env file. It can
# contain arbitrary customer credentials and is data, not executable shell.
dotenv_value() {
  { sed -n "s/^$1=//p" .env 2>/dev/null || true; } | tail -1
}

# Reuse the live compose project instead of assuming a historical name.
# During the Expiscor -> Lodge rename some hosts ran under ``expiscor``
# while newer hosts run under ``lodge``. Building with the wrong project
# name creates unused images and leaves the live stack on stale assets.
resolve_compose_project() {
  local container project=
  if [ -z "${COMPOSE_PROJECT_NAME:-}" ]; then
    for container in lodge-nginx expiscor-nginx; do
      project=$(docker inspect "$container" \
        --format '{{ index .Config.Labels "com.docker.compose.project" }}' \
        2>/dev/null || true)
      [ "$project" = "<no value>" ] && project=
      [ -n "$project" ] && break
    done
    COMPOSE_PROJECT_NAME=${project:-lodge}
  fi
  export COMPOSE_PROJECT_NAME
}

# Add the operator's own Compose overlay when the checkout has one. It goes last,
# after whichever files Compose would otherwise read.
add_hosted_compose_overlay() {
  local overlay="$REPO/scripts/deploy/docker-compose.hosted-rates.yml" files
  [ -f "$overlay" ] || return 0
  files=${COMPOSE_FILE:-$(dotenv_value COMPOSE_FILE)}
  if [ -z "$files" ]; then
    files="$REPO/docker-compose.yml"
    [ ! -f "$REPO/docker-compose.override.yml" ] || files="$files:$REPO/docker-compose.override.yml"
  fi
  # A re-executed deploy inherits a COMPOSE_FILE that already has it.
  case ":$files:" in
    *":$overlay:"*) ;;
    *) files="$files:$overlay" ;;
  esac
  export COMPOSE_FILE="$files"
}

# Azure consumption deployments keep only the latency-sensitive control plane
# on the VM; the external override removes the local data-plane services.
# Sets RUNTIME_MODE for the caller.
export_deploy_compose_env() {
  if [ -f "$REPO/.env.config" ] && { [ ! -f "$REPO/.env" ] || [ "$REPO/.env.config" -nt "$REPO/.env" ]; }; then
    python3 /usr/local/lib/lodge/keyvault_runtime.py --repo "$REPO" || return 1
  fi
  resolve_compose_project
  RUNTIME_MODE=$(dotenv_value LODGE_RUNTIME_MODE)
  if [ "$RUNTIME_MODE" = "azure-consumption" ]; then
    export COMPOSE_FILE="$REPO/docker-compose.yml:$REPO/docker-compose.external.yml"
  fi
  add_hosted_compose_overlay
  LODGE_IMAGE_REGISTRY=${LODGE_IMAGE_REGISTRY:-$(dotenv_value LODGE_IMAGE_REGISTRY)}
  LODGE_NGINX_RUNTIME_DIR=${LODGE_NGINX_RUNTIME_DIR:-$(dotenv_value LODGE_NGINX_RUNTIME_DIR)}
  LODGE_NGINX_RUNTIME_DIR=${LODGE_NGINX_RUNTIME_DIR:-./nginx/runtime}
  LODGE_PUBLIC_HOST=${LODGE_PUBLIC_HOST:-$(dotenv_value LODGE_PUBLIC_HOST)}
  export LODGE_IMAGE_REGISTRY LODGE_NGINX_RUNTIME_DIR LODGE_PUBLIC_HOST
}
