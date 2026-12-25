from __future__ import annotations

import os
import subprocess
from pathlib import Path

_ROOT = Path(__file__).parents[4]


def test_stopping_renewer_reaps_its_exact_sleep_process(tmp_path: Path) -> None:
    harness = r"""
set -euo pipefail
REPO=$1
WORKER_ADMISSION_RENEW_INTERVAL_SECONDS=3600
admission() { return 0; }
source "$REPO/scripts/lib/worker-admission-renewal.sh"
start_worker_admission_renewer admission deploy-a
renewer_pid=$worker_admission_renewer_pid
for _ in {1..100}; do
  sleeper_pid=$(pgrep -P "$renewer_pid" sleep || true)
  if [[ "$sleeper_pid" =~ ^[0-9]+$ ]]; then
    break
  fi
  sleep 0.01
done
[[ "$sleeper_pid" =~ ^[0-9]+$ ]]
stop_worker_admission_renewer
! kill -0 "$renewer_pid" 2>/dev/null
! kill -0 "$sleeper_pid" 2>/dev/null
"""
    env = {**os.environ, "TMPDIR": str(tmp_path)}

    subprocess.run(
        ["bash", "-c", harness, "renewal-cleanup-test", str(_ROOT)],
        check=True,
        env=env,
        capture_output=True,
        text=True,
        timeout=5,
    )


def test_stopping_after_repeated_sleep_exits_does_not_kill_unrelated_process(
    tmp_path: Path,
) -> None:
    harness = r"""
set -euo pipefail
REPO=$1
WORKER_ADMISSION_RENEW_INTERVAL_SECONDS=0.05
admission() { return 0; }
source "$REPO/scripts/lib/worker-admission-renewal.sh"
sleep 10 &
unrelated_pid=$!
trap 'kill "$unrelated_pid" 2>/dev/null || true; wait "$unrelated_pid" 2>/dev/null || true' EXIT
start_worker_admission_renewer admission deploy-a
renewer_pid=$worker_admission_renewer_pid
sleep 0.3
for _ in {1..100}; do
  current_sleeper_pid=$(pgrep -P "$renewer_pid" sleep || true)
  if [[ "$current_sleeper_pid" =~ ^[0-9]+$ ]]; then
    break
  fi
  sleep 0.01
done
[[ "$current_sleeper_pid" =~ ^[0-9]+$ ]]
stop_worker_admission_renewer
! kill -0 "$renewer_pid" 2>/dev/null
! kill -0 "$current_sleeper_pid" 2>/dev/null
kill -0 "$unrelated_pid"
"""

    subprocess.run(
        ["bash", "-c", harness, "renewal-race-test", str(_ROOT)],
        check=True,
        env={**os.environ, "TMPDIR": str(tmp_path)},
        capture_output=True,
        text=True,
        timeout=5,
    )
