"""Retire the warm rollback API slot only when it alone blocks schema activation."""

import subprocess
from pathlib import Path

ROOT = Path(__file__).parents[4]
LIBRARIES = [
    ROOT / "scripts/lib/api-blue-green.sh",
    ROOT / "scripts/lib/deploy-schema-activation.sh",
]
RELEASE_ID = "sha256:" + "b" * 64
OLD_ID = "sha256:" + "e" * 64


def run_retire(tmp_path, containers, *, slot="green"):
    """``containers`` are (name, image) pairs of running API containers."""
    (tmp_path / "containers").write_text("".join(f"{n}|{i}\n" for n, i in containers))
    (tmp_path / "slot").write_text(slot + "\n" if slot else "")
    events = tmp_path / "events"
    result = subprocess.run(
        [
            "bash",
            "-c",
            f"""
set -euo pipefail
LOG=/dev/null
COMPOSE_PROJECT_NAME=lodge
API_SLOT_FILE="$TEST_ROOT/slot"
log() {{ echo "$*"; }}
# The real ``timeout`` cannot run a shell function.
timeout() {{ shift; "$@"; }}
docker() {{
  case "$1" in
    ps)
      if [[ " $* " == *" -q "* ]]; then
        cut -d '|' -f1 "$TEST_ROOT/containers"
      else
        local prefix="$*"; prefix=${{prefix##*name=}}; prefix=${{prefix%% *}}
        cut -d '|' -f1 "$TEST_ROOT/containers" | grep "^$prefix" || true
      fi ;;
    inspect)
      shift 2
      local id
      for id in "$@"; do
        awk -F '|' -v id="$id" '$1 == id {{print "/" $1 "|" $2}}' "$TEST_ROOT/containers"
      done ;;
    stop) shift 3; echo "stop $*" >> "$TEST_EVENTS" ;;
    rm) shift; echo "rm $*" >> "$TEST_EVENTS" ;;
    *) return 2 ;;
  esac
}}
source {LIBRARIES[0]}
source {LIBRARIES[1]}
retire_warm_api_slot {RELEASE_ID}
""",
        ],
        env={"TEST_ROOT": str(tmp_path), "TEST_EVENTS": str(events), "PATH": "/usr/bin:/bin"},
        text=True,
        capture_output=True,
        timeout=10,
    )
    return result, events.read_text().splitlines() if events.exists() else []


def test_old_warm_slot_is_drained_and_removed(tmp_path):
    result, events = run_retire(
        tmp_path,
        [
            ("lodge-api-green-1", RELEASE_ID),
            ("lodge-api-green-2", RELEASE_ID),
            ("lodge-api-blue-1", OLD_ID),
            ("lodge-api-blue-2", OLD_ID),
        ],
    )
    assert result.returncode == 0, result.stderr
    assert "retiring warm blue slot" in result.stdout
    # One stop drains both replicas within a single grace period.
    assert events == [
        "stop lodge-api-blue-1 lodge-api-blue-2",
        "rm lodge-api-blue-1 lodge-api-blue-2",
    ]


def test_current_warm_slot_is_kept(tmp_path):
    result, events = run_retire(
        tmp_path, [("lodge-api-green-1", RELEASE_ID), ("lodge-api-blue-1", RELEASE_ID)]
    )
    assert result.returncode == 0, result.stderr
    assert events == []


def test_old_container_outside_the_warm_slot_keeps_rollback(tmp_path):
    result, events = run_retire(
        tmp_path,
        [
            ("lodge-api-green-1", RELEASE_ID),
            ("lodge-api-blue-1", OLD_ID),
            ("lodge-api-legacy-3", OLD_ID),
        ],
    )
    assert result.returncode == 0, result.stderr
    assert events == []


def test_stale_active_slot_never_retires_the_serving_generation(tmp_path):
    # The record says blue is active, but blue runs the old image: nothing
    # proves the release serves, so neither slot may be retired.
    result, events = run_retire(
        tmp_path,
        [("lodge-api-green-1", RELEASE_ID), ("lodge-api-blue-1", OLD_ID)],
        slot="blue",
    )
    assert result.returncode == 0, result.stderr
    assert events == []


def test_unnamed_active_slot_retires_nothing(tmp_path):
    result, events = run_retire(
        tmp_path, [("lodge-api-green-1", RELEASE_ID), ("lodge-api-blue-1", OLD_ID)], slot=""
    )
    assert result.returncode == 0, result.stderr
    assert events == []
