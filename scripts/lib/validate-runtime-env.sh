#!/usr/bin/env bash
# Validate public-origin settings before a production cutover. The caller
# supplies runtime_service_enabled and log so this helper shares the deploy's
# selected service set and logging destination.

validate_runtime_env() {
  local env_path=$1 required_name required_value realtime_public_url

  if runtime_service_enabled app-ide; then
    for required_name in LODGE_FRONTEND_URL LODGE_APP_IDE_PUBLIC_ORIGIN; do
      required_value=$(sed -n "s/^${required_name}=//p" "$env_path" 2>/dev/null | tail -1)
      if [ -z "$required_value" ]; then
        log "ABORT: ${required_name} is required when the app IDE is enabled."
        return 1
      fi
    done
  fi

  if runtime_service_enabled realtime; then
    realtime_public_url=$(
      sed -n 's/^LODGE_REALTIME_HOCUSPOCUS_WS_URL=//p' "$env_path" 2>/dev/null | tail -1
    )
    if [ -z "$realtime_public_url" ]; then
      log "ABORT: LODGE_REALTIME_HOCUSPOCUS_WS_URL is required when realtime is enabled."
      return 1
    fi
    # Without the shared service token the API refuses every collaboration
    # connection in any tenant that has collaboration limits (the Standard
    # preset sets them), and the editor can only report it as a refusal.
    # Never ship a realtime server that cannot authenticate to the API.
    if [ -z "$(sed -n 's/^LODGE_REALTIME_SERVICE_TOKEN=//p' "$env_path" 2>/dev/null | tail -1)" ]; then
      log "ABORT: LODGE_REALTIME_SERVICE_TOKEN is required when realtime is enabled" \
        "(generate one with: openssl rand -hex 32)."
      return 1
    fi
  fi
}
