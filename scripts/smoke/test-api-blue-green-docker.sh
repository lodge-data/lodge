#!/usr/bin/env bash
set -euo pipefail

script_dir=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$script_dir/../.." && pwd)
proof_root=$(mktemp -d "$repo/.bluegreen-proof.XXXXXX")
export COMPOSE_PROJECT_NAME="lodge-bluegreen-proof-$$"
export COMPOSE_FILE="$proof_root/compose.yml"
export TEST_NGINX_CONTAINER="$COMPOSE_PROJECT_NAME-nginx"
export TEST_ROOT="$proof_root"
export LODGE_NGINX_RUNTIME_DIR="$proof_root/runtime"
export API_SLOT_FILE="$proof_root/active-slot"
export LODGE_NGINX_CONTAINER="$TEST_NGINX_CONTAINER"
export LODGE_API_METRICS_NETWORK="${COMPOSE_PROJECT_NAME}_metrics"
export LODGE_API_NETWORK="${COMPOSE_PROJECT_NAME}_edge"
export API_NETWORK="$LODGE_API_NETWORK"
export LODGE_API_CANDIDATE_SOAK_SECONDS=2
HEALTH_WAIT_SECONDS=8
LOG="$proof_root/deploy.log"

ip_holders=()
cleanup() {
  for holder in "${ip_holders[@]}"; do docker rm -f "$holder" >/dev/null 2>&1 || true; done
  docker compose -f "$proof_root/compose.yml" down --remove-orphans --volumes \
    >/dev/null 2>&1 || true
  docker image rm \
    "$COMPOSE_PROJECT_NAME-api:v1" \
    "$COMPOSE_PROJECT_NAME-api:v2" \
    "$COMPOSE_PROJECT_NAME-api:v3" \
    "$COMPOSE_PROJECT_NAME-api:bad" >/dev/null 2>&1 || true
  rm -rf "$proof_root"
}
finish() {
  local status=$?
  if [ "$status" -ne 0 ]; then
    echo "blue/green Docker proof failed; deployment log follows" >&2
    tail -100 "$LOG" >&2 2>/dev/null || true
  fi
  cleanup
  exit "$status"
}
trap finish EXIT

mkdir -p "$proof_root/runtime" "$proof_root/frontend"
cat >"$proof_root/server.py" <<'PY'
import os
import signal
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

release = os.environ["RELEASE"]
ready = os.environ["READY"] == "1"
signal.signal(signal.SIGTERM, lambda *_args: os._exit(0))

class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/healthz/ready":
            self.send_response(200 if ready else 503)
            body = b"ready" if ready else b"not ready"
        elif self.path == "/slow":
            time.sleep(3)
            self.send_response(200)
            body = release.encode()
        elif self.path == "/metrics":
            self.send_response(200)
            body = f'lodge_release_info{{release="{release}"}} 1\n'.encode()
        else:
            self.send_response(200)
            body = release.encode()
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, _format, *_args):
        return

ThreadingHTTPServer(("0.0.0.0", 8000), Handler).serve_forever()
PY
cat >"$proof_root/Dockerfile" <<'DOCKERFILE'
FROM python:3.12-alpine
RUN apk add --no-cache curl
ARG RELEASE
ARG READY=1
ENV RELEASE=$RELEASE READY=$READY
COPY server.py /server.py
RUN printf '%s\n' "$RELEASE" > /release
CMD ["python", "/server.py"]
DOCKERFILE
cat >"$proof_root/nginx.conf" <<'NGINX'
events {}
http {
  resolver 127.0.0.11 valid=1s ipv6=off;
  include /etc/nginx/runtime/api-upstream.conf;
  server {
    listen 8080;
    location /sidecar { proxy_pass http://realtime:8000; }
    location / { proxy_pass http://lodge_api; }
  }
}
NGINX
cat >"$proof_root/runtime/api-upstream.conf" <<'UPSTREAM'
upstream lodge_api {
  zone lodge_api 256k;
  server api:8000 resolve;
  keepalive 32;
}
UPSTREAM
cat >"$proof_root/compose.yml" <<'COMPOSE'
services:
  api:
    image: ${TEST_API_IMAGE}
    networks: [edge, internal, metrics]
    restart: unless-stopped
    healthcheck:
      test: ["CMD", "curl", "-fsS", "http://127.0.0.1:8000/healthz/ready"]
      interval: 1s
      timeout: 2s
      retries: 3
  realtime:
    image: ${TEST_API_IMAGE}
    networks:
      edge:
        aliases: [realtime-edge]
      internal: {}
  worker:
    image: ${TEST_API_IMAGE}
    networks: [internal]
  frontend-sync:
    image: ${TEST_API_IMAGE}
    command: ["sh", "-c", "cp /release /frontend-dist/release"]
    volumes:
      - ${TEST_ROOT}/frontend:/frontend-dist
    networks: [internal]
  nginx:
    image: nginx:1.29-alpine
    container_name: ${TEST_NGINX_CONTAINER}
    command: ["nginx", "-g", "daemon off;", "-c", "/etc/lodge-nginx/nginx.conf"]
    volumes:
      - ${TEST_ROOT}/nginx.conf:/etc/lodge-nginx/nginx.conf:ro
      - ${TEST_ROOT}/runtime:/etc/nginx/runtime:ro
    networks: [internal]
networks:
  edge:
    name: ${COMPOSE_PROJECT_NAME}_edge
  internal:
    name: ${COMPOSE_PROJECT_NAME}_internal
  metrics:
    name: ${COMPOSE_PROJECT_NAME}_metrics
    internal: true
COMPOSE

build_api() {
  local release=$1 ready=${2:-1}
  docker build --quiet --build-arg "RELEASE=$release" --build-arg "READY=$ready" \
    -t "$COMPOSE_PROJECT_NAME-api:$release" "$proof_root" >/dev/null
}
for release in v1 v2 v3; do build_api "$release"; done
build_api bad 0

export TEST_API_IMAGE="$COMPOSE_PROJECT_NAME-api:v1"
docker compose -f "$proof_root/compose.yml" up -d --wait --wait-timeout 30 --scale api=2 api nginx worker realtime >/dev/null
probe_image="$COMPOSE_PROJECT_NAME-api:v1"
API_NETWORK="${COMPOSE_PROJECT_NAME}_internal"
edge_fetch() {
  docker run --rm --network "$API_NETWORK" --entrypoint curl "$probe_image" \
    -fsS "http://nginx:8080$1"
}
deadline=$(( $(date +%s) + 15 ))
until [ "$(edge_fetch / 2>/dev/null || true)" = v1 ]; do
  if [ "$(date +%s)" -ge "$deadline" ]; then
    echo "initial edge did not become ready" >&2
    docker compose ps >&2
    docker logs "$TEST_NGINX_CONTAINER" >&2 || true
    exit 1
  fi
  sleep 1
done

# Simulate deployment of the updated production proxy name before its reload.
python3 - "$proof_root/nginx.conf" <<'PYCONFIG'
from pathlib import Path
import sys
path = Path(sys.argv[1])
path.write_text(path.read_text().replace("http://realtime:8000", "http://realtime-edge:8000"))
PYCONFIG
if python3 "$repo/scripts/deploy/migrate-edge-network.py" \
  --project "$COMPOSE_PROJECT_NAME" --nginx "$TEST_NGINX_CONTAINER" \
  --runtime-dir "$proof_root/runtime" --health-url http://127.0.0.1:1/unreachable; then
  echo 'failed migration unexpectedly succeeded' >&2
  exit 1
fi
[ "$(edge_fetch /)" = v1 ]

edge_fetch /slow >"$proof_root/migration-slow-result" &
migration_request=$!
sleep 1
python3 "$repo/scripts/deploy/migrate-edge-network.py" \
  --project "$COMPOSE_PROJECT_NAME" --nginx "$TEST_NGINX_CONTAINER" \
  --runtime-dir "$proof_root/runtime" --health-url http://127.0.0.1:8080/healthz/ready
wait "$migration_request"
[ "$(cat "$proof_root/migration-slow-result")" = v1 ]
API_NETWORK="$LODGE_API_NETWORK"
# A repeat on an already separated proxy must not reload workers.
workers_before=$(docker top "$TEST_NGINX_CONTAINER" -eo pid,args | grep 'nginx: worker process')
python3 "$repo/scripts/deploy/migrate-edge-network.py" \
  --project "$COMPOSE_PROJECT_NAME" --nginx "$TEST_NGINX_CONTAINER" \
  --runtime-dir "$proof_root/runtime" --health-url http://127.0.0.1:8080/healthz/ready
[ "$workers_before" = "$(docker top "$TEST_NGINX_CONTAINER" -eo pid,args | grep 'nginx: worker process')" ]
[ "$(edge_fetch /)" = v1 ]
[ "$(edge_fetch /sidecar)" = v1 ]
if docker inspect --format '{{json .NetworkSettings.Networks}}' "$TEST_NGINX_CONTAINER" | grep -q '"'"${COMPOSE_PROJECT_NAME}_internal"'"'; then
  echo 'proxy remains on backend network' >&2
  exit 1
fi

worker_id=$(docker compose ps -q worker)
worker_ip=$(docker inspect --format "{{with index .NetworkSettings.Networks \"${COMPOSE_PROJECT_NAME}_internal\"}}{{.IPAddress}}{{end}}" "$worker_id")
if docker run --rm --network "$API_NETWORK" --entrypoint curl "$probe_image" \
  -fsS --max-time 3 "http://$worker_ip:8000/healthz/ready"; then
  echo 'edge network can directly reach backend-only worker' >&2
  exit 1
fi

log() { printf '%s\n' "$*" >>"$LOG"; }
smoke_passes() { "$1" "$2"; }
source "$repo/scripts/lib/api-blue-green.sh"
# This small test stack uses a 1 GiB floor. On macOS the Docker VM, rather
# than the host shell, owns the Linux memory accounting used by the gate.
API_STAGING_MIN_AVAILABLE_KB=1048576
if [ ! -r /proc/meminfo ]; then
  api_staging_available_kb() {
    docker exec "$TEST_NGINX_CONTAINER" awk '$1 == "MemAvailable:" { print $2; exit }' /proc/meminfo
  }
fi
restore_frontend_from_image() {
  docker run --rm --network none -v "$proof_root/frontend:/frontend-dist" \
    "$1" sh -c 'cp /release /frontend-dist/release'
}
assert_database_metrics_owner() {
  local slot=$1 desired=$2 name aliases count=0
  for name in $(slot_container_names "$slot" "$desired"); do
    aliases=$(docker inspect --format \
      "{{json (index .NetworkSettings.Networks \"$LODGE_API_METRICS_NETWORK\").Aliases}}" "$name")
    if printf '%s' "$aliases" | grep -q '"api-database-metrics"'; then
      count=$((count + 1))
    fi
  done
  [ "$count" -eq 1 ]
  docker run --rm --network "$LODGE_API_METRICS_NETWORK" --entrypoint curl "$probe_image" \
    -fsS --max-time 3 http://api-database-metrics:8000/metrics | grep -q "release=\"$expected_release\""
}

# The previous generation is kept for rollback but holds no memory.
assert_slot_parked() {
  local slot=$1 desired=$2
  [ -z "$(running_slot_container_names "$slot")" ] || {
    echo "previous $slot generation is still running" >&2
    exit 1
  }
  [ "$(existing_slot_container_names "$slot" | wc -l)" -eq "$desired" ]
}

expected_release=v2
test_smoke() {
  [ "$(edge_fetch /)" = "$expected_release" ]
  edge_fetch /metrics | grep -q "release=\"$expected_release\""
}

export TEST_API_IMAGE="$COMPOSE_PROJECT_NAME-api:v2"
blue_green_replace_api 2 test_smoke lodge.test
[ "$(active_api_slot)" = blue ]
assert_database_metrics_owner blue 2
[ "$(cat "$proof_root/frontend/release")" = v2 ]

edge_fetch /slow >"$proof_root/slow-result" &
slow_pid=$!
sleep 1
expected_release=v3
export TEST_API_IMAGE="$COMPOSE_PROJECT_NAME-api:v3"
blue_green_replace_api 3 test_smoke lodge.test
wait "$slow_pid"
[ "$(cat "$proof_root/slow-result")" = v2 ]
[ "$(active_api_slot)" = green ]
assert_database_metrics_owner green 3
assert_slot_parked blue 2

# A stopped standby must stay stopped across a deploy tick.
park_inactive_api_slot
assert_slot_parked blue 2

# Docker can reassign bridge addresses during a host restart. Force every
# selected replica onto a different address, without reloading nginx.
for name in $(slot_container_names green 3); do
  old_ip=$(docker inspect --format "{{with index .NetworkSettings.Networks \"$API_NETWORK\"}}{{.IPAddress}}{{end}}" "$name")
  docker network disconnect "$API_NETWORK" "$name"
  holder="$name-old-ip"
  ip_holders+=("$holder")
  docker run -d --name "$holder" --network "$API_NETWORK" --ip "$old_ip" \
    --entrypoint sleep "$probe_image" 300 >/dev/null
  docker network connect "$API_NETWORK" "$name"
done
deadline=$(( $(date +%s) + 20 ))
until test_smoke; do
  if [ "$(date +%s)" -ge "$deadline" ]; then
    echo "active slot failed after Docker address reassignment" >&2
    exit 1
  fi
  sleep 1
done

expected_release=v2
rollback_api_slot 2 test_smoke lodge.test
[ "$(active_api_slot)" = blue ]
assert_database_metrics_owner blue 2
[ "$(cat "$proof_root/frontend/release")" = v2 ]
assert_slot_parked green 3

# Self-heal: a standby started outside the deploy script is stopped again.
# shellcheck disable=SC2046 # generated slot names, split on purpose
docker start $(slot_container_names green 3) >/dev/null
park_inactive_api_slot
assert_slot_parked green 3
test_smoke

expected_release=bad
export TEST_API_IMAGE="$COMPOSE_PROJECT_NAME-api:bad"
if blue_green_replace_api 2 test_smoke lodge.test; then
  echo "unready candidate unexpectedly activated" >&2
  exit 1
fi
[ "$(active_api_slot)" = blue ]
expected_release=v2
test_smoke
[ -z "$(existing_slot_container_names green)" ]

# Upgrade an already attached generation that lacks the singleton alias.
for name in $(slot_container_names blue 2); do
  docker network disconnect "$LODGE_API_METRICS_NETWORK" "$name"
  docker network connect --alias api "$LODGE_API_METRICS_NETWORK" "$name"
done
connect_metrics_containers $(slot_container_names blue 2)
assert_database_metrics_owner blue 2
connect_metrics_containers $(slot_container_names blue 2)
assert_database_metrics_owner blue 2

for name in $(slot_container_names blue 2); do
  internal_aliases=$(docker inspect --format \
    "{{json (index .NetworkSettings.Networks \"$API_NETWORK\").Aliases}}" "$name")
  if printf '%s' "$internal_aliases" | grep -q '"api"'; then
    echo "named API slot $name unexpectedly owns api on the request network" >&2
    exit 1
  fi
  metrics_aliases=$(docker inspect --format \
    "{{json (index .NetworkSettings.Networks \"$LODGE_API_METRICS_NETWORK\").Aliases}}" "$name")
  printf '%s' "$metrics_aliases" | grep -q '"api"'
  [ "$(docker inspect --format '{{.HostConfig.RestartPolicy.Name}}' "$name")" = unless-stopped ]
done

echo "blue/green Docker proof passed: readiness isolation, graceful in-flight drain, stopped standby, failed-candidate containment, metrics routing, frontend pairing, and rollback"
