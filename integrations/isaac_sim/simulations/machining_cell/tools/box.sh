#!/bin/bash
# Drive the Linux RTX render box from the Mac. Usage: tools/box.sh <sync|build|smoke|demo|clip|pull|status>
# All Isaac and Blender work happens on the box under ~/lodge-film-work/machining-cell/.
set -euo pipefail
BOX="${BOX:?Set BOX=user@host in the environment}"
# SSH_CFG: an ssh config with ControlMaster for the host, so one Tailscale check covers a whole session
SSH="ssh${SSH_CFG:+ -F $SSH_CFG}"
WORK=lodge-film-work/machining-cell
REPO_ROOT="$(cd "$(dirname "$0")/../../../.." && pwd)"
CELL=integrations/isaac_sim/simulations/machining_cell
ISAAC_ENV='export LD_LIBRARY_PATH=$HOME/.local/share/isaacsim-compat/libxml2-noble/root/usr/lib/x86_64-linux-gnu ACCEPT_EULA=Y PRIVACY_CONSENT=Y; PY=$HOME/.local/share/isaacsim-6.0.1/bin/python'
REMOTE_CELL="$WORK/repo/$CELL"
OUT="\$HOME/$WORK/out"

case "${1:-}" in
  status)
    $SSH "$BOX" "nvidia-smi --query-gpu=name,memory.used,memory.total,utilization.gpu --format=csv; pgrep -af 'isaac|blender' || echo 'no isaac or blender processes'" ;;
  sync)
    $SSH "$BOX" "mkdir -p $WORK/repo"
    (cd "$REPO_ROOT" && rsync -e "$SSH" -azR --delete --exclude __pycache__ --exclude .pytest_cache \
        "$CELL" landing/tools/plant-twin "$BOX:$WORK/repo/") ;;
  build)
    $SSH "$BOX" "cd $REMOTE_CELL && blender/build_all.sh ${*:2}" ;;
  smoke)
    $SSH "$BOX" "$ISAAC_ENV; cd $REMOTE_CELL && mkdir -p $OUT && \$PY run_cell.py --headless --smoke \
        --events-jsonl $OUT/smoke-events.jsonl --evidence-jsonl $OUT/smoke-evidence.jsonl" ;;
  demo)
    $SSH "$BOX" "$ISAAC_ENV; cd $REMOTE_CELL && mkdir -p $OUT && rm -rf $OUT/frames && \$PY run_cell.py --headless \
        --scenario demo --capture-dir $OUT/frames --fps 30 \
        --events-jsonl $OUT/demo-events.jsonl --evidence-jsonl $OUT/demo-evidence.jsonl ${*:2}" ;;
  clip)
    $SSH "$BOX" "cd $WORK/out && ffmpeg -y -framerate 30 -i frames/frame_%05d.png -c:v libx264 -pix_fmt yuv420p -crf 18 demo.mp4" ;;
  pull)
    mkdir -p "${2:-out}"
    rsync -e "$SSH" -az "$BOX:$WORK/out/" "${2:-out}/" ;;
  *) echo "usage: $0 <status|sync|build|smoke|demo|clip|pull>"; exit 2 ;;
esac
