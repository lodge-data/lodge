#!/usr/bin/env bash
# High-confidence secret scanner for release hygiene and CI.
#
# The scanner deliberately prints only file paths / commit metadata, not
# matching lines, so a CI log cannot become the next leak. It is not a
# replacement for a dedicated scanner such as Gitleaks or TruffleHog before a
# public release; it is a fast baseline guard that catches the common, costly
# mistakes.

set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
SCAN_HISTORY=0

for arg in "$@"; do
    case "$arg" in
        --history) SCAN_HISTORY=1 ;;
        *)
            echo "usage: scripts/security/secret-scan.sh [--history]" >&2
            exit 2
            ;;
    esac
done

PATTERN='(AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{35}|(^|[^A-Za-z0-9_-])sk-[A-Za-z0-9_-]{20,}|xox[baprs]-[A-Za-z0-9-]{10,}|gh[pousr]_[A-Za-z0-9_]{30,}|-----BEGIN (RSA |OPENSSH |EC |DSA |PRIVATE )?PRIVATE KEY-----)'
KNOWN_TEST_VALUES='(AKIAIOSFODNN7EXAMPLE|AKIAEXAMPLEACCESSKEY|sk-test-sentinel-[A-Za-z0-9_-]+|sk-proj-abc[A-Za-z0-9_-]+|sk-live-0123456789abcdefghijk|sk-platform-must-never-be-used|example: "-----BEGIN PRIVATE KEY-----")'
PATHSPEC=(
    ':!uv.lock'
    ':!frontend/package-lock.json'
    ':!services/realtime/package-lock.json'
    ':!backend/requirements.lock'
    ':!docs/openapi.json'
    ':!docs/public-openapi.json'
    ':!scripts/security/secret-scan.sh'
)

status=0

echo "== tracked sensitive filenames =="
tracked_sensitive="$(
    git -C "$ROOT" ls-files |
        grep -E '(^|/)(\.env($|\.)|id_rsa|id_ed25519|.*\.(pem|key|p12|pfx)|service-account.*\.json|kubeconfig)$' |
        grep -vE '(^|/)\.env\.example$' || true
)"
if [[ -n "$tracked_sensitive" ]]; then
    echo "$tracked_sensitive"
    status=1
else
    echo "ok"
fi

echo
echo "== current tree token patterns =="
current_hits="$(
    git -C "$ROOT" grep -I -n -E "$PATTERN" -- "${PATHSPEC[@]}" 2>/dev/null |
        grep -vE "$KNOWN_TEST_VALUES" |
        cut -d: -f1 |
        sort -u
)"
if [[ -n "$current_hits" ]]; then
    echo "$current_hits"
    status=1
else
    echo "ok"
fi

if [[ "$SCAN_HISTORY" -eq 1 ]]; then
    echo
    echo "== history token patterns =="
    history_hits="$(
        git -C "$ROOT" log --all --format='%H %ad %s' --date=short -G "$PATTERN" -- "${PATHSPEC[@]}" |
            sed -n '1,120p'
    )"
    if [[ -n "$history_hits" ]]; then
        echo "$history_hits"
        status=1
    else
        echo "ok"
    fi
fi

exit "$status"
