#!/bin/bash
# Build every cell asset: Blender generator (audited, exported to USD) then USD post-processing.
# usage: ./build_all.sh [vmc lathe cmm saw props parts]
set -euo pipefail
cd "$(dirname "$0")"
BLENDER="${BLENDER:-$HOME/blender/blender-5.0.1-linux-x64/blender}"
export MC_OUT="${MC_OUT:-$HOME/lodge-film-work/machining-cell/assets}"
export LD_LIBRARY_PATH=$HOME/.local/share/isaacsim-compat/libxml2-noble/root/usr/lib/x86_64-linux-gnu
export ACCEPT_EULA=Y PRIVACY_CONSENT=Y
PY=$HOME/.local/share/isaacsim-6.0.1/bin/python
STEPS=${*:-vmc lathe cmm saw props parts}
mkdir -p "$MC_OUT/usd" "$MC_OUT/logs"
for step in $STEPS; do
  echo "== $step"
  log="$MC_OUT/logs/build_${step}.log"
  if ! "$BLENDER" -b --python-exit-code 1 --python "build_${step}.py" >"$log" 2>&1; then
    grep -E "FLOATER|AUDIT|rror|Traceback|File \"" "$log" | tail -40 || true
    echo "blender failed for $step (full log: $log)"
    exit 1
  fi
  grep -E "BBOX|AUDIT|FLOATER" "$log" || true
done
for usd in "$MC_OUT"/usd/*.usd; do
  case "$usd" in *_isaac.usd) continue ;; esac
  "$PY" post_usd.py "$usd" 2>&1 | grep -E "^POST|^FIXED|rror|Traceback" || true
done
ls -la "$MC_OUT"/usd/*_isaac.usd
