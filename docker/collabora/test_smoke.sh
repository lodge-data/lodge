#!/usr/bin/env bash
# Smoke test for the Collabora sidecar + nginx /collabora/ reverse-proxy.
#
# Runs from any host with docker; spins up an ephemeral Collabora container
# and an nginx container that uses Lodge's nginx.conf (with stubbed hostnames
# so api/realtime resolve to localhost). Verifies both:
#   1. Collabora's /hosting/discovery XML is reachable on :9980
#   2. The same XML is reachable through nginx at /collabora/hosting/discovery
#
# Cleans up everything on exit, including on Ctrl-C. Exit 0 = both checks
# behaved; non-zero = first failure logged.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
NGINX_CONF="$REPO_ROOT/nginx/nginx.conf"
COLLABORA_IMAGE="${COLLABORA_IMAGE:-collabora/code:24.04.10.1.1}"
NGINX_NETWORK="lodge-collabora-smoke-net"
COLLABORA_NAME="lodge-collabora-smoke"
NGINX_NAME="lodge-nginx-smoke"

cleanup() {
    docker rm -f "$NGINX_NAME" "$COLLABORA_NAME" >/dev/null 2>&1 || true
    docker network rm "$NGINX_NETWORK" >/dev/null 2>&1 || true
    rm -rf "${HOME}"/.cache/lodge-collabora-smoke-certs
}
trap cleanup EXIT

echo "== preflight =="
[[ -f "$NGINX_CONF" ]] || { echo "FAIL: $NGINX_CONF not found"; exit 1; }
echo "  nginx.conf at $NGINX_CONF"

echo "== prepare TLS certs =="
mkdir -p "${HOME}"/.cache/lodge-collabora-smoke-certs
openssl req -x509 -newkey rsa:2048 \
    -keyout "${HOME}"/.cache/lodge-collabora-smoke-certs/privkey.pem \
    -out "${HOME}"/.cache/lodge-collabora-smoke-certs/fullchain.pem \
    -days 1 -nodes -subj "/CN=lodge-smoke" >/dev/null 2>&1
echo "  self-signed cert created"

echo "== isolate network =="
docker network create "$NGINX_NETWORK" >/dev/null

echo "== start collabora =="
# NOTE: no --security-opt no-new-privileges here. Collabora's
# coolforkit-caps binary is setcap'd with cap_sys_chroot/cap_fowner/
# cap_chown at image-build time; no-new-privileges zeros file
# capabilities at exec, so the sandbox can never set up its per-doc
# chroots. The compose entry is configured the same way for the
# same reason.
docker run -d --name "$COLLABORA_NAME" \
    --network "$NGINX_NETWORK" \
    --network-alias collabora \
    -e "aliasgroup1=https://localhost:443" \
    -e "JWT_SECRET=smoke-test-secret" \
    -e "extra_params=--o:ssl.enable=false --o:ssl.termination=true --o:admin_console.enable=false" \
    -e "DONT_GEN_SSL_CERT=true" \
    --cap-add MKNOD \
    "$COLLABORA_IMAGE" >/dev/null

echo -n "  waiting for /hosting/discovery"
# The Collabora image ships curl but not wget; use curl for the probe.
for i in $(seq 1 90); do
    if docker exec "$COLLABORA_NAME" curl -fsS --max-time 3 \
        http://127.0.0.1:9980/hosting/discovery >/dev/null 2>&1; then
        echo " (ready after ${i}x2s)"
        break
    fi
    [[ $i -eq 90 ]] && { echo " TIMEOUT"; docker logs --tail 30 "$COLLABORA_NAME"; exit 1; }
    echo -n "."
    sleep 2
done

echo "== check 1: collabora hosting/discovery serves XML =="
discovery="$(docker exec "$COLLABORA_NAME" curl -fsS \
    http://127.0.0.1:9980/hosting/discovery)"
[[ "$discovery" == *"<wopi-discovery>"* ]] || {
    echo "  FAIL: response missing <wopi-discovery>"
    echo "  Got: ${discovery:0:200}..."
    exit 1
}
[[ "$discovery" == *"wordprocessingml.document"* ]] || {
    echo "  FAIL: docx capability not advertised"
    exit 1
}
echo "  PASS: discovery XML valid, docx capability advertised"

echo "== check 2: nginx routes /collabora/* to collabora =="
# Stub upstream hostnames the rest of nginx.conf references so its parse
# step passes — only collabora needs to actually resolve for this test.
docker run -d --name "$NGINX_NAME" \
    --network "$NGINX_NETWORK" \
    --add-host api:127.0.0.1 \
    --add-host realtime:127.0.0.1 \
    -p 127.0.0.1:8443:443 \
    -v "$NGINX_CONF":/etc/nginx/nginx.conf:ro \
    -v "${HOME}"/.cache/lodge-collabora-smoke-certs:/etc/nginx/certs:ro \
    nginx:alpine >/dev/null

sleep 2  # nginx boots in <1s but give it slack

response="$(curl -sS -k https://127.0.0.1:8443/collabora/hosting/discovery)"
[[ "$response" == *"<wopi-discovery>"* ]] || {
    echo "  FAIL: nginx didn't return discovery XML"
    echo "  Got: ${response:0:200}..."
    docker logs --tail 20 "$NGINX_NAME"
    exit 1
}
echo "  PASS: nginx /collabora/hosting/discovery returns valid XML"

echo "== check 3: rate-limit zone exists (returns 200 not 429 for normal load) =="
for i in 1 2 3 4 5; do
    status="$(curl -sS -k -o /dev/null -w '%{http_code}' \
        https://127.0.0.1:8443/collabora/hosting/discovery)"
    [[ "$status" == "200" ]] || {
        echo "  FAIL: request $i returned $status (rate limit too aggressive?)"
        exit 1
    }
done
echo "  PASS: 5x sequential requests all 200"

echo
echo "All checks OK."
