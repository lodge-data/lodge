#!/usr/bin/env bash

# Keep the public edge attached to the separate monitoring project when that
# project exists. The monitoring network is deliberately optional so a fresh
# app install can boot before the monitoring stack is provisioned.
ensure_monitoring_network_for_nginx() {
  local network=${LODGE_MONITORING_NETWORK:-lodge-monitoring_default}
  local nginx_container=${LODGE_NGINX_CONTAINER:-lodge-nginx}

  docker inspect "$nginx_container" >/dev/null 2>&1 || return 0
  docker network inspect "$network" >/dev/null 2>&1 || return 0

  if docker network inspect "$network" \
      --format '{{range $id, $container := .Containers}}{{println $container.Name}}{{end}}' \
      | grep -Fqx "$nginx_container"; then
    return 0
  fi

  docker network connect "$network" "$nginx_container"
}
