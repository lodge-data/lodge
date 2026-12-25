#!/usr/bin/env bash
# Validate COPY inputs against the effective production Dockerfile and ignore rules.
set -euo pipefail
repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$repo_root"
docker buildx build --check --target backend \
  --build-arg 'BUILDKIT_DOCKERFILE_CHECK=experimental=CopyIgnoredFile;error=true' .
