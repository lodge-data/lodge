#!/usr/bin/env bash
# lodge-release-selection-v1

# Keep the complete release's source, configuration, helpers and images together.
# A pinned re-exec retains descriptor 9 and does not chase a moving Main head.
select_deploy_release() {
  git fetch --prune origin "$BRANCH" >>"$LOG" 2>&1 || return 1
  LOCAL=$(git rev-parse HEAD)
  REMOTE=$(git rev-parse "origin/$BRANCH")
  DEPLOYED=$(cat "$DEPLOYED_SHA_FILE" 2>/dev/null || echo none)
  local tip=$REMOTE pin=${LODGE_DEPLOY_PINNED_SHA:-}
  if [ -n "$pin" ]; then
    if [ "$pin" != "$LOCAL" ] || ! git merge-base --is-ancestor "$pin" "$tip"; then
      log "ABORT: pinned release is not the checkout on Main's history"
      return 1
    fi
    REMOTE=$pin
    if [ "$DEPLOYED" != none ] && ! git merge-base --is-ancestor "$DEPLOYED" "$REMOTE"; then
      log "ABORT: pinned release would roll back or diverge from the deployed release"
      return 1
    fi
    return 0
  fi
  if [ "$REMOTE" = "$DEPLOYED" ] && [ "$FORCE_DEPLOY" != 1 ]; then
    converge_batch_workers || true
    return 75
  fi
  # Reject local divergence and reload the newest selector before choosing.
  if ! git merge-base --is-ancestor "$LOCAL" "$REMOTE"; then
    log "ABORT: checkout contains commits outside Main's history"
    return 1
  fi
  git merge --ff-only "origin/$BRANCH" >>"$LOG" 2>&1 || return 1
  reexec_updated_deploy "$LOCAL" "$REMOTE"
  registry_release_enabled || return 0
  validate_registry_release_settings || return 1
  authenticate_release_registry || return 1
  if [ "$DEPLOYED" != none ] && ! git merge-base --is-ancestor "$DEPLOYED" "$tip"; then
    log "ABORT: deployed release is not on Main's history"
    return 1
  fi
  local candidate candidates
  candidates=$(git rev-list --first-parent --max-count=32 "$tip") || return 1
  for candidate in $candidates; do
    if [ "$candidate" = "$DEPLOYED" ] && [ "$FORCE_DEPLOY" != 1 ]; then break; fi
    if [ "$DEPLOYED" != none ] && ! git merge-base --is-ancestor "$DEPLOYED" "$candidate"; then break; fi
    # Pre-protocol scripts would fetch Main again and lose the selected release.
    if ! git show "$candidate:scripts/lib/deploy-release-selection.sh" 2>/dev/null |
      grep -qx '# lodge-release-selection-v1'; then continue; fi
    REMOTE=$candidate
    if ! release_marker_exists; then continue; fi
    log "selected complete release ${REMOTE:0:10} (Main ${tip:0:10}, deployed ${DEPLOYED:0:10})"
    if [ "$candidate" != "$tip" ]; then
      git checkout --detach "$candidate" >>"$LOG" 2>&1 || return 1
      export LODGE_DEPLOY_PINNED_SHA=$candidate
      reexec_updated_deploy "$tip" "$candidate"
    fi
    return 0
  done
  log "no newer complete compatible release among the latest 32 Main commits; keeping current release"
  return 75
}
