#!/usr/bin/env bash

acquire_deploy_lock() {
  # The descriptor survives re-exec so updated deployment code can activate
  # for its own release without opening an overlap window.
  [ "${LODGE_DEPLOY_LOCK_HELD:-0}" = 1 ] && return 0
  exec 9>"$LOCK"
  flock -n 9 || return 1
  export LODGE_DEPLOY_LOCK_HELD=1
}

reexec_updated_deploy() {
  local previous=$1 release=$2
  [ "$previous" != "$release" ] || return 0
  [ "${LODGE_DEPLOY_REEXEC_SHA:-}" != "$release" ] || return 0
  export LODGE_DEPLOY_REEXEC_SHA=$release
  log "reloading deployment logic from ${release:0:10}"
  if [ "$FORCE_DEPLOY" = 1 ]; then
    exec "$REPO/scripts/deploy/auto_deploy.sh" --force
  fi
  exec "$REPO/scripts/deploy/auto_deploy.sh"
}
