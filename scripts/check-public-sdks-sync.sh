#!/usr/bin/env bash
# Fails if regenerating the public SDKs would change any committed file.
#
# The generated TypeScript/Python clients under sdks/generated, and
# docs/public-openapi.json, must always match what
# ./scripts/generate-public-sdks produces from the live route graph. Nothing
# regenerates them automatically, so this is the guard against silent drift
# between the committed generated code and the spec/generator that produced
# it.
set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$repo_root"

python3 scripts/check-agent-instructions.py

watched_paths=(docs/public-openapi.json sdks/generated)

if [[ -n "$(git status --porcelain -- "${watched_paths[@]}")" ]]; then
  echo "error: working tree already has uncommitted changes under ${watched_paths[*]}; run this on a clean checkout" >&2
  git status --short -- "${watched_paths[@]}" >&2
  exit 1
fi

bash scripts/generate-public-sdks

# status, not diff: a newly generated (untracked) file is drift too.
if [[ -n "$(git status --porcelain -- "${watched_paths[@]}")" ]]; then
  echo >&2
  echo "error: regenerating the public SDKs changed committed files. Run" >&2
  echo "  ./scripts/generate-public-sdks" >&2
  echo "and commit the result." >&2
  echo >&2
  git status --short -- "${watched_paths[@]}" >&2
  exit 1
fi

echo "public SDKs are in sync with docs/public-openapi.json"
