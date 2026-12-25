#!/usr/bin/env bash
# Typecheck and test packages/gpu-graph against frontend/node_modules.
#
# Inside this repository the package has no install of its own: the frontend
# consumes its source, so it must build against exactly the dependency versions
# the frontend ships. Linking frontend/node_modules makes that true by
# construction and costs no disk. Run `npm ci` in frontend/ first.
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
package="$root/packages/gpu-graph"
modules="$root/frontend/node_modules"

if [ ! -d "$modules" ]; then
  echo "check-gpu-graph-package: $modules is missing; run npm ci in frontend/ first" >&2
  exit 1
fi
if [ -e "$package/node_modules" ] && [ ! -L "$package/node_modules" ]; then
  echo "check-gpu-graph-package: $package/node_modules is a real install; remove it so the package builds against the frontend's dependencies" >&2
  exit 1
fi
ln -sfn ../../frontend/node_modules "$package/node_modules"

cd "$package"
"$modules/.bin/tsc" -p tsconfig.json --noEmit
"$modules/.bin/vitest" run
