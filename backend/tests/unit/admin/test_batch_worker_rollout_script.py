from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

_ROOT = Path(__file__).parents[4]


@pytest.mark.parametrize("fail_general", ["0", "1"])
@pytest.mark.parametrize("preserve_capacity", ["0", "1"])
@pytest.mark.parametrize("job_lane", ["materialization", "resolution", "general"])
def test_job_mode_never_reactivates_retired_app(
    tmp_path: Path, fail_general: str, preserve_capacity: str, job_lane: str
) -> None:
    harness = _HARNESS.replace(
        "converge_batch_workers || true",
        """batch_workers_env() {
  if [ "$1" = "$JOB_ENV" ]; then
    printf '%s\\n' materialization-jobs
  elif [ "$1" = LODGE_BATCH_WORKERS_PRESERVE_CAPACITY ]; then
    printf '%s\\n' "$PRESERVE_CAPACITY"
  fi
}
converge_batch_workers || true""",
    )
    result = subprocess.run(
        ["bash", "-c", harness, "rollout-test", str(tmp_path), str(_ROOT)],
        env={
            **os.environ,
            "WORKER_ADMISSION_RENEW_INTERVAL_SECONDS": "0.05",
            "FAIL_GENERAL": fail_general,
            "PRESERVE_CAPACITY": preserve_capacity,
            "JOB_ENV": f"LODGE_{job_lane.upper()}_WORKERS_JOB",
        },
        capture_output=True,
        text=True,
        timeout=5,
        check=True,
    )
    assert "containerapp_job_release.py" in result.stdout
    app_name = "lodge-batch-workers" if job_lane == "general" else f"lodge-{job_lane}-workers"
    assert f"converge-worker-fleet --name {app_name}" not in result.stdout
    assert f"capture-capacity:{app_name}" not in result.stdout
    assert "--lane general" in result.stdout
    if job_lane == "general" and fail_general == "1":
        assert "fleet update deferred" in result.stdout
        assert "gate:" not in result.stdout
        return
    other_lane = "resolution" if job_lane == "materialization" else "materialization"
    assert f"--lane {other_lane}" in result.stdout
    assert result.stdout.index("containerapp_job_release.py") < result.stdout.index("gate:")


_HARNESS = r"""
set -euo pipefail
tmp=$1
REPO=$2
LOG="$tmp/deploy.log"
DEPLOYED_SHA_FILE="$tmp/deployed-sha"
BATCH_WORKERS_IMAGE_FILE="$tmp/worker-image"
LODGE_IMAGE_REGISTRY="registry.example"
WORKER_ADMISSION_RENEW_INTERVAL_SECONDS=${WORKER_ADMISSION_RENEW_INTERVAL_SECONDS:-0.05}
printf '%040d\n' 1 >"$DEPLOYED_SHA_FILE"
: >"$tmp/events"

registry_release_enabled() { return 0; }
authenticate_release_registry() { return 0; }
log() { printf 'log:%s\n' "$*" >>"$tmp/events"; }
docker() { return 0; }
active_api_exec() {
  printf 'api:%s\n' "$*" >>"$tmp/events"
  if [ "${FAIL_RENEW:-0}" = 1 ] && [[ "$*" == *"queue_admission renew"* ]]; then
    return 1
  fi
  return 0
}
gate_calls=0
poll_drain_leases() {
  gate_calls=$((gate_calls + 1))
  printf 'gate:%s:%s\n' "$gate_calls" "$3" >>"$tmp/events"
  if [ "${FENCE_COLLISION:-0}" = 1 ] && [ "$gate_calls" -eq 1 ]; then
    return 1
  fi
  return 0
}
python3() {
  if [ "$1" = -c ]; then
    printf 'deploy-token\n'
  elif [ "$2" = get-capacity ]; then
    printf 'capture-capacity:%s\n' "$4" >>"$tmp/events"
    printf '%s\n' \
      '{"backend_index":0,"container_resources":[{"cpu":3.5,"memory":"11Gi"}],"non_backend_names":[],"scale":{"maxReplicas":4,"minReplicas":2,"rules":[]}}'
  elif [ "$2" = check-worker-fleet ]; then
    if [ "${CURRENT_TARGET:-0}" = 1 ]; then
      printf 'registry.example/lodge-backend:%040d\n' 1
    else
      printf 'registry.example/lodge-backend:old\n'
    fi
    drift_lanes=",${DRIFT_LANES:-general,materialization,resolution},"
    if [ "${CURRENT_CONVERGED:-0}" != 1 ] && [[ "$drift_lanes" == *",$6,"* ]]; then
      printf '%s\n' "${DRIFT_REASONS:-image}"
      return 3
    fi
  else
    printf 'converge-fleet:%s\n' "$*" >>"$tmp/events"
    if [ "${STALE_MATERIAL:-0}" = 1 ] \
      && [[ "$*" == *"--lane materialization"* ]] \
      && [[ "$*" == *"--preserve-capacity"* ]]; then
      return 3
    fi
    if [ "${STALE_RESOLUTION:-0}" = 1 ] \
      && [[ "$*" == *"--lane resolution"* ]] \
      && [[ "$*" == *"--preserve-capacity"* ]] \
      && [[ "$*" != *"--restore-capacity"* ]]; then
      return 3
    fi
    if [[ "$*" == *"--patch-marker "* ]]; then
      patch_marker="$*"
      patch_marker=${patch_marker#*--patch-marker }
      patch_marker=${patch_marker%% *}
      : >"$patch_marker"
    fi
    printf 'patch:%s\n' "$*" >>"$tmp/events"
    if [ "${SLOW_MATERIAL:-0}" = 1 ] && [[ "$*" == *"--lane materialization"* ]]; then
      sleep 0.05
    fi
    target_image="registry.example/lodge-backend:0000000000000000000000000000000000000001"
    if [ "${FAIL_GENERAL:-0}" = 1 ] \
      && [[ "$*" == *"--lane general"* ]] \
      && [[ "$*" == *"--image $target_image"* ]]; then
      return 1
    fi
    if [ "${FAIL_GENERAL_ALWAYS:-0}" = 1 ] && [[ "$*" == *"--lane general"* ]]; then
      return 1
    fi
  fi
}

source "$REPO/scripts/lib/batch-workers-rollout.sh"
if [ "${PRESERVE_CAPACITY:-0}" = 1 ] || [ -n "${PRESERVE_CAPACITY_SETTING:-}" ]; then
  batch_workers_env() {
    if [ "$1" = LODGE_BATCH_WORKERS_PRESERVE_CAPACITY ]; then
      printf '%s\n' "${PRESERVE_CAPACITY_SETTING:-1}"
    else
      sed -n "s/^$1=//p" "$REPO/.env" 2>/dev/null | tail -1
    fi
  }
fi
converge_batch_workers || true
cat "$tmp/events"
"""


def _run(
    tmp_path: Path,
    *,
    collision: bool = False,
    current_target: bool = False,
    current_converged: bool = False,
    preserve_capacity: bool = False,
) -> str:
    env = dict(os.environ)
    env["FENCE_COLLISION"] = "1" if collision else "0"
    env["CURRENT_TARGET"] = "1" if current_target else "0"
    env["CURRENT_CONVERGED"] = "1" if current_converged else "0"
    env["FAIL_GENERAL"] = "0"
    env["FAIL_RENEW"] = "0"
    env["SLOW_MATERIAL"] = "0"
    env["PRESERVE_CAPACITY"] = "1" if preserve_capacity else "0"
    env["STALE_MATERIAL"] = "0"
    env["STALE_RESOLUTION"] = "0"
    result = subprocess.run(
        ["bash", "-c", _HARNESS, "rollout-test", str(tmp_path), str(_ROOT)],
        check=True,
        capture_output=True,
        text=True,
        env=env,
    )
    return result.stdout


def test_rollout_pause_wraps_image_update(tmp_path: Path) -> None:
    events = _run(tmp_path).splitlines()

    acquire = next(
        index for index, value in enumerate(events) if "queue_admission acquire" in value
    )
    updates = [index for index, value in enumerate(events) if value.startswith("converge-fleet:")]
    release = next(
        index for index, value in enumerate(events) if "queue_admission release" in value
    )
    assert len(updates) == 3
    assert acquire < updates[0] < updates[1] < updates[2] < release
    assert "--name lodge-materialization-workers --lane materialization" in events[updates[0]]
    assert "--name lodge-resolution-workers --lane resolution" in events[updates[1]]
    assert "--name lodge-batch-workers --lane general" in events[updates[2]]
    gate = next(
        index
        for index, value in enumerate(events)
        if value == "gate:1:batch workers admission fence"
    )
    assert acquire < gate < updates[0]
    renewals = [index for index, value in enumerate(events) if "queue_admission renew" in value]
    assert len(renewals) == 4
    assert acquire < renewals[0] < updates[0]
    assert updates[0] < renewals[1] < updates[1]
    assert updates[1] < renewals[2] < updates[2]
    assert updates[2] < renewals[3] < release


def test_drain_timeout_releases_pause_without_updating(tmp_path: Path) -> None:
    events = _run(tmp_path, collision=True).splitlines()

    assert not any(value.startswith("converge-fleet:") for value in events)
    assert any("queue_admission acquire" in value for value in events)
    assert any("queue_admission release" in value for value in events)
    assert any("deferred until admitted work drains" in value for value in events)


def test_target_template_without_marker_still_runs_full_convergence(tmp_path: Path) -> None:
    events = _run(tmp_path, current_target=True).splitlines()

    assert sum(value.startswith("converge-fleet:") for value in events) == 3
    assert any("queue_admission acquire" in value for value in events)
    assert any("queue_admission release" in value for value in events)


def test_preserve_capacity_captures_and_forwards_each_lane_snapshot(tmp_path: Path) -> None:
    events = _run(tmp_path, preserve_capacity=True).splitlines()
    updates = [value for value in events if value.startswith("converge-fleet:")]
    captures = [
        index for index, value in enumerate(events) if value.startswith("capture-capacity:")
    ]
    first_gate = next(index for index, value in enumerate(events) if value.startswith("gate:"))

    assert len(updates) == 3
    assert len(captures) == 3
    assert max(captures) < first_gate
    for update in updates:
        assert "--preserve-capacity" in update
        assert "--capacity-snapshot" in update
        assert '"container_resources"' in update
    assert not any("capacity snapshot was malformed" in value for value in events)


def test_invalid_preserve_capacity_setting_fails_closed(tmp_path: Path) -> None:
    env = dict(os.environ)
    env.update(
        FENCE_COLLISION="0",
        CURRENT_TARGET="0",
        CURRENT_CONVERGED="0",
        FAIL_GENERAL="0",
        FAIL_RENEW="0",
        PRESERVE_CAPACITY_SETTING="typo",
    )
    result = subprocess.run(
        ["bash", "-c", _HARNESS, "rollout-test", str(tmp_path), str(_ROOT)],
        check=True,
        capture_output=True,
        text=True,
        env=env,
    )
    events = result.stdout.splitlines()
    assert not any(value.startswith("converge-fleet:") for value in events)


def test_stale_first_lane_does_not_trigger_capacity_restore(tmp_path: Path) -> None:
    env = dict(os.environ)
    env.update(
        FENCE_COLLISION="0",
        CURRENT_TARGET="0",
        CURRENT_CONVERGED="0",
        FAIL_GENERAL="0",
        FAIL_RENEW="0",
        PRESERVE_CAPACITY="1",
        STALE_MATERIAL="1",
        STALE_RESOLUTION="0",
    )
    result = subprocess.run(
        ["bash", "-c", _HARNESS, "rollout-test", str(tmp_path), str(_ROOT)],
        check=True,
        capture_output=True,
        text=True,
        env=env,
    )
    events = result.stdout.splitlines()
    assert sum(value.startswith("converge-fleet:") for value in events) == 1
    assert not any(value.startswith("patch:") for value in events)
    assert not any("--restore-capacity" in value for value in events)


def test_stale_second_lane_restores_only_first_lane(tmp_path: Path) -> None:
    env = dict(os.environ)
    env.update(
        FENCE_COLLISION="0",
        CURRENT_TARGET="0",
        CURRENT_CONVERGED="0",
        FAIL_GENERAL="0",
        FAIL_RENEW="0",
        PRESERVE_CAPACITY="1",
        STALE_MATERIAL="0",
        STALE_RESOLUTION="1",
    )
    result = subprocess.run(
        ["bash", "-c", _HARNESS, "rollout-test", str(tmp_path), str(_ROOT)],
        check=True,
        capture_output=True,
        text=True,
        env=env,
    )
    events = result.stdout.splitlines()
    updates = [value for value in events if value.startswith("converge-fleet:")]
    assert len(updates) == 3
    assert "--lane materialization" in updates[0]
    assert "--lane resolution" in updates[1]
    assert "--lane materialization" in updates[2]
    assert "--restore-capacity" in updates[2]
    assert "--lane resolution" not in updates[2]
    assert not any("--lane general" in value for value in updates)


def test_fully_converged_fleet_skips_fence_and_update(tmp_path: Path) -> None:
    events = _run(
        tmp_path,
        current_target=True,
        current_converged=True,
    ).splitlines()

    assert not any(value.startswith("converge-fleet:") for value in events)
    assert not any("queue_admission acquire" in value for value in events)
    assert (
        events.count("log:worker apps converged on lodge-backend:0000000000; no roll needed") == 1
    )
    assert (tmp_path / "worker-image").read_text().strip() == (
        "registry.example/lodge-backend:" + "0" * 39 + "1"
    )

    # The next tick on the same release stays silent.
    (tmp_path / "events").write_text("")
    repeat = _run(tmp_path, current_target=True, current_converged=True).splitlines()
    assert not any(value.startswith("log:") for value in repeat)


def test_roll_log_names_the_drifted_lane_and_reason(tmp_path: Path) -> None:
    env = dict(os.environ)
    env.update(
        FENCE_COLLISION="0",
        CURRENT_TARGET="1",
        CURRENT_CONVERGED="0",
        FAIL_GENERAL="0",
        FAIL_RENEW="0",
        SLOW_MATERIAL="0",
        DRIFT_LANES="materialization",
        DRIFT_REASONS="topology,scale",
    )
    result = subprocess.run(
        ["bash", "-c", _HARNESS, "rollout-test", str(tmp_path), str(_ROOT)],
        check=True,
        capture_output=True,
        text=True,
        env=env,
    )
    events = result.stdout.splitlines()
    decision = next(value for value in events if "converging lodge-backend:" in value)

    assert decision.endswith("because of: materialization(topology,scale)")
    assert "general(" not in decision
    assert "resolution(" not in decision
    assert any("queue_admission acquire" in value for value in events)
    assert sum(value.startswith("converge-fleet:") for value in events) == 3


def test_last_app_failure_rolls_all_apps_back_before_releasing(tmp_path: Path) -> None:
    env = dict(os.environ)
    env.update(
        FENCE_COLLISION="0",
        CURRENT_TARGET="0",
        CURRENT_CONVERGED="0",
        FAIL_GENERAL="1",
        FAIL_RENEW="0",
        PRESERVE_CAPACITY="1",
    )
    result = subprocess.run(
        ["bash", "-c", _HARNESS, "rollout-test", str(tmp_path), str(_ROOT)],
        check=True,
        capture_output=True,
        text=True,
        env=env,
    )
    events = result.stdout.splitlines()
    updates = [value for value in events if value.startswith("converge-fleet:")]

    assert len(updates) == 6
    assert all("--preserve-capacity" in value for value in updates)
    assert all("--restore-capacity" in value for value in updates[3:])
    assert "--lane materialization" in updates[3]
    assert "--image registry.example/lodge-backend:old" in updates[3]
    assert "--lane resolution" in updates[4]
    assert "--image registry.example/lodge-backend:old" in updates[4]
    assert "--lane general" in updates[5]
    release = next(i for i, value in enumerate(events) if "queue_admission release" in value)
    assert release > events.index(updates[5])


def test_failed_rollback_releases_the_pause_and_defers_to_next_tick(tmp_path: Path) -> None:
    env = dict(os.environ)
    env.update(
        FENCE_COLLISION="0",
        CURRENT_TARGET="0",
        CURRENT_CONVERGED="0",
        FAIL_GENERAL="0",
        FAIL_GENERAL_ALWAYS="1",
        FAIL_RENEW="0",
        SLOW_MATERIAL="0",
    )
    result = subprocess.run(
        ["bash", "-c", _HARNESS, "rollout-test", str(tmp_path), str(_ROOT)],
        check=True,
        capture_output=True,
        text=True,
        env=env,
    )
    events = result.stdout.splitlines()
    updates = [value for value in events if value.startswith("converge-fleet:")]

    assert len(updates) == 6
    release = next(i for i, value in enumerate(events) if "queue_admission release" in value)
    assert release > events.index(updates[5])
    assert any("update and rollback failed; next tick retries" in value for value in events)
    assert not any("remains paused" in value for value in events)


def test_renewal_failure_stops_rollout_and_leaves_owner_pause_intact(tmp_path: Path) -> None:
    env = dict(os.environ)
    env.update(
        FENCE_COLLISION="0",
        CURRENT_TARGET="0",
        CURRENT_CONVERGED="0",
        FAIL_GENERAL="0",
        FAIL_RENEW="1",
        SLOW_MATERIAL="0",
    )
    result = subprocess.run(
        ["bash", "-c", _HARNESS, "rollout-test", str(tmp_path), str(_ROOT)],
        check=True,
        capture_output=True,
        text=True,
        env=env,
    )
    events = result.stdout.splitlines()

    assert any("queue_admission acquire" in value for value in events)
    assert any("queue_admission renew" in value for value in events)
    assert not any(value.startswith("converge-fleet:") for value in events)
    assert not any("queue_admission release" in value for value in events)
    assert any("pause ownership or renewal was lost" in value for value in events)


def test_background_renewer_runs_during_a_slow_convergence(tmp_path: Path) -> None:
    env = dict(os.environ)
    env.update(
        FENCE_COLLISION="0",
        CURRENT_TARGET="0",
        CURRENT_CONVERGED="0",
        FAIL_GENERAL="0",
        FAIL_RENEW="0",
        SLOW_MATERIAL="1",
        WORKER_ADMISSION_RENEW_INTERVAL_SECONDS="0.01",
    )
    result = subprocess.run(
        ["bash", "-c", _HARNESS, "rollout-test", str(tmp_path), str(_ROOT)],
        check=True,
        capture_output=True,
        text=True,
        env=env,
    )
    events = result.stdout.splitlines()
    renewals = [value for value in events if "queue_admission renew" in value]

    assert len(renewals) > 4
    assert any("queue_admission release" in value for value in events)


_ALL_JOBS = """batch_workers_env() {
  case "$1" in
    LODGE_GENERAL_WORKERS_JOB) printf '%s\\n' lodge-general-jobs ;;
    LODGE_MATERIALIZATION_WORKERS_JOB) printf '%s\\n' lodge-materialization-jobs ;;
    LODGE_RESOLUTION_WORKERS_JOB) printf '%s\\n' lodge-resolution-jobs ;;
  esac
}
active_api_exec() {
  printf 'api:%s\\n' "$*" >>"$tmp/events"
  if [ "${FAIL_PUBLISH:-0}" = 1 ] && [[ "$*" == *"worker_release"* ]]; then
    return 1
  fi
}
converge_batch_workers || true"""


@pytest.mark.parametrize("fail_publish", [False, True])
def test_release_marker_follows_every_job_template(tmp_path: Path, fail_publish: bool) -> None:
    """Executions stop admitting on the marker, so it must not precede a template."""

    harness = _HARNESS.replace("converge_batch_workers || true", _ALL_JOBS, 1)
    result = subprocess.run(
        ["bash", "-c", harness, "rollout-test", str(tmp_path), str(_ROOT)],
        env={**os.environ, "FAIL_PUBLISH": "1" if fail_publish else "0"},
        capture_output=True,
        text=True,
        timeout=5,
        check=True,
    )
    events = result.stdout
    sha = "0" * 39 + "1"
    publish = events.index(f"api:python -m backend.core.ops.worker_release {sha}")
    for lane in ("materialization", "resolution", "general"):
        release = events.index(f"--name lodge-{lane}-jobs")
        assert release < publish
    assert "gate:" not in events
    image_file = tmp_path / "worker-image"
    if fail_publish:
        assert not image_file.exists()
        assert "could not publish worker release" in events
    else:
        assert image_file.read_text().strip().endswith(sha)
