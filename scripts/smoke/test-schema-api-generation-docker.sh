#!/usr/bin/env bash
# Exercise the shipped verification gate with isolated, networkless containers.
set -euo pipefail

repo=$(cd "$(dirname "$0")/../.." && pwd)
proof=$(mktemp -d)
COMPOSE_PROJECT_NAME="lodge-schema-proof-$$"
release=1111111111111111111111111111111111111111
LODGE_IMAGE_REGISTRY=$COMPOSE_PROJECT_NAME
target="$LODGE_IMAGE_REGISTRY/lodge-backend:$release"
old="$COMPOSE_PROJECT_NAME/old-api:proof"
base=$(docker image inspect --format '{{.Id}}' "${LODGE_TEST_API_IMAGE:-redis:alpine}")
containers=()
images=()
cleanup() {
  local identity status=0
  for identity in "${containers[@]}"; do
    # Activation removes a retired warm slot itself.
    docker inspect "$identity" >/dev/null 2>&1 || continue
    docker rm -fv "$identity" >/dev/null 2>&1 || status=1
  done
  for identity in "${images[@]}"; do
    docker image rm "$identity" >/dev/null 2>&1 || status=1
  done
  rm -rf "$proof"
  return "$status"
}
finish() {
  local status=$?
  cleanup || status=1
  [ "$status" -ne 0 ] || echo 'PASS: owned proof containers, volumes and image tags removed'
  exit "$status"
}
trap finish EXIT
LOG="$proof/activation.log"
DEPLOYED_SHA_FILE="$proof/deployed"
BATCH_WORKERS_IMAGE_FILE="$proof/batch"
API_SLOT_FILE="$proof/slot"
SMOKE_SCRIPT=unused
printf '%s\n' "$release" >"$DEPLOYED_SHA_FILE"
printf '%s\n' "$target" >"$BATCH_WORKERS_IMAGE_FILE"
echo blue >"$API_SLOT_FILE"
log() { echo "$*" | tee -a "$LOG"; }
registry_mode=registry
registry_release_enabled() { [ "$registry_mode" = registry ]; }
batch_workers_env() { return 0; }
smoke_passes() { echo smoke >>"$proof/events"; }
# shellcheck source=scripts/lib/api-blue-green.sh
source "$repo/scripts/lib/api-blue-green.sh"
# shellcheck source=scripts/lib/deploy-schema-activation.sh
source "$repo/scripts/lib/deploy-schema-activation.sh"
# Redis has no application migration command. Only its real Docker generation
# inventory is under test; database activation and public smoke are recorded.
active_api_exec() {
  case "${*: -1}" in
    pending) echo pending ;;
    activate) echo activate >>"$proof/events" ;;
    *) return 1 ;;
  esac
}

# Config-only images reuse a cached base; no pull, ports, GPU or build context.
for image in "$target" "$old"; do
  if docker image inspect "$image" >/dev/null 2>&1; then
    echo "Refusing an existing proof image: $image" >&2
    exit 1
  fi
done
seed=$(docker create --network none --name "$COMPOSE_PROJECT_NAME-image-source" "$base")
containers+=("$seed")
docker commit --change "LABEL org.opencontainers.image.revision=$release"   "$seed" "$target"
images+=("$target")
current_image=$(docker image inspect --format '{{.Id}}' "$target")
docker commit --change   'LABEL org.opencontainers.image.revision=0000000000000000000000000000000000000000'   "$seed" "$old"
images+=("$old")
create_container() {
  local name=$1 project=$2 service=$3 image=$4
  created=$(docker create --network none --name "$name" \
    --label "com.docker.compose.project=$project" \
    --label "com.docker.compose.service=$service" "$image")
  containers+=("$created")
}
start() {
  create_container "$@"
  docker start "$created" >/dev/null
}
expect_pending() {
  rm -f "$proof/events"
  activate_deployed_schema
  [ ! -e "$proof/events" ] || { echo 'activation escaped its API barrier' >&2; exit 1; }
}
expect_activation() {
  rm -f "$proof/events"
  activate_deployed_schema
  [ "$(cat "$proof/events")" = $'activate\nsmoke' ]
}
start "$COMPOSE_PROJECT_NAME-api-blue-1" "$COMPOSE_PROJECT_NAME" api "$target"
start "$COMPOSE_PROJECT_NAME-api-blue-2" "$COMPOSE_PROJECT_NAME" api "$target"
start "$COMPOSE_PROJECT_NAME-foreign" "$COMPOSE_PROJECT_NAME-foreign" api "$old"
start "$COMPOSE_PROJECT_NAME-worker" "$COMPOSE_PROJECT_NAME" worker "$old"
create_container "$COMPOSE_PROJECT_NAME-stopped" "$COMPOSE_PROJECT_NAME" api "$old"
expect_activation

warm="$COMPOSE_PROJECT_NAME-api-green-1"
legacy="$COMPOSE_PROJECT_NAME-api-legacy-3"
start "$warm" "$COMPOSE_PROJECT_NAME" api "$old"
start "$legacy" "$COMPOSE_PROJECT_NAME" api "$old"
expect_pending
for container in "$warm" "$legacy"; do
  grep -F "$container" "$LOG" >/dev/null
  [ "$(docker inspect --format '{{.State.Running}}' "$container")" = true ]
done
# An old API outside the warm slot keeps rollback: nothing is retired.
docker stop --time 2 "$legacy" >/dev/null
# With the warm slot as the only old generation, activation retires it first.
expect_activation
if docker inspect "$warm" >/dev/null 2>&1; then
  echo 'activation did not retire the old warm slot' >&2
  exit 1
fi
grep -F "retiring warm green slot" "$LOG" >/dev/null

# A stale active-slot record cannot borrow another healthy generation.
echo green >"$API_SLOT_FILE"
expect_pending
echo blue >"$API_SLOT_FILE"
expect_activation
# Exercise the supported local path with an actual Compose render. A retagged
# local image cannot borrow the current containers as release authority.
registry_mode=local
export COMPOSE_FILE="$proof/compose.yml"
printf 'services:\n  api:\n    image: %s\n' "$target" >"$COMPOSE_FILE"
expect_activation
docker tag "$old" "$target"
expect_pending
docker tag "$current_image" "$target"
expect_activation
printf 'PASS: all running APIs verified; old legacy APIs deferred; old warm slot retired; foreign/worker/stopped containers ignored; stale active generation refused.\n'
