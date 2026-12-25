#!/usr/bin/env bash
# Replace the production edge container (lodge-nginx) under control.
#
# Run ON the app host from the repo checkout, at a quiet hour, with an
# external probe running:
#   sudo /opt/lodge/scripts/nginx/nginx-replace.sh
#
# Deploys never recreate nginx: configuration changes are a graceful reload
# (docs/operations/zero-downtime-deploys.md). A change to the nginx service definition
# itself, such as its `logging` block, or a new base image therefore takes
# effect only through this script.
#
# New connections are refused while the old container stops and the new one
# binds 80/443. nginx's graceful stop waits for every open websocket, so a
# default stop holds the ports closed for Docker's full 10 s stop timeout
# (measured 10.3 s). This stops with a 1 s timeout instead (measured 1.4 s),
# which still gives in-flight requests a second to finish. Open websockets
# and streams drop either way and clients reconnect.
#
# Environment:
#   LODGE_NGINX_IMAGE  image to run; defaults to the one running now, so the
#                      replacement changes only the service definition.
#   LODGE_PUBLIC_HOST  host the post-replacement smoke checks (lodgeplatform.com).
set -euo pipefail

REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
NGINX=lodge-nginx
HOST=${LODGE_PUBLIC_HOST:-lodgeplatform.com}
cd "$REPO"
source "$REPO/scripts/lib/deploy-env.sh"
source "$REPO/scripts/lib/monitoring-network.sh"

# Hold the deploy lock so an auto-deploy tick cannot converge alongside us.
exec 9>"$LOCK"
flock -w 600 9 || { echo "ERROR: a deploy has held the lock for 10 minutes; retry later." >&2; exit 1; }

export_deploy_compose_env
if [ -n "${LODGE_NGINX_IMAGE:-}" ]; then
  docker pull -q "$LODGE_NGINX_IMAGE" >/dev/null
else
  LODGE_NGINX_IMAGE=$(docker inspect "$NGINX" --format '{{.Config.Image}}')
fi
export LODGE_NGINX_IMAGE

# The new container must mount what the running one mounts; anything else is
# a routing change, not a replacement.
running_mounts=$(docker inspect "$NGINX" \
  --format '{{range .Mounts}}{{.Destination}}={{if eq .Type "volume"}}{{.Name}}{{else}}{{.Source}}{{end}}{{"\n"}}{{end}}' | sed '/^$/d' | sort)
planned_mounts=$(docker compose config --format json | python3 -c '
import json, os, sys
nginx = json.load(sys.stdin)["services"]["nginx"]
project = os.environ["COMPOSE_PROJECT_NAME"]
for mount in nginx["volumes"]:
    source = mount["source"]
    if mount["type"] == "volume":
        source = f"{project}_{source}"
    print(mount["target"] + "=" + source)
' | sort)
if [ "$running_mounts" != "$planned_mounts" ]; then
  echo "ERROR: the planned nginx mounts differ from the running container:" >&2
  diff <(echo "$running_mounts") <(echo "$planned_mounts") >&2 || true
  exit 1
fi
docker exec "$NGINX" nginx -t -c /etc/lodge-nginx/nginx.conf

echo "replacing $NGINX with $LODGE_NGINX_IMAGE"
docker compose up -d --no-build --no-deps --timeout 1 nginx

deadline=$(( $(date +%s) + 60 ))
until curl -sk -o /dev/null --max-time 1 --resolve "$HOST:443:127.0.0.1" "https://$HOST/healthz/live"; do
  [ "$(date +%s)" -lt "$deadline" ] || { echo "ERROR: $NGINX is not serving on 443" >&2; exit 1; }
  sleep 0.2
done
# The monitoring network is attached out of band and a new container lacks it.
ensure_monitoring_network_for_nginx

docker inspect "$NGINX" --format 'logging: {{.HostConfig.LogConfig.Type}} {{.HostConfig.LogConfig.Config}}'
"$REPO/scripts/deploy/post_deploy_smoke.sh" "$HOST"
