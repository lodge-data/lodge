"""A scheduled task's lease holds the scheduler through every restart a deploy makes.

A backup can start on a scheduler container the deploy has just converged. If
the API cutover then fails, the rollback restarts every service it converged, so
a gate that ran only once, before the backup existed, would let it kill
``pg_dump`` partway. These drive the shipped Bash with
stubbed Docker and Redis.
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from backend.tests.unit.admin.test_deploy_drain_script import (
    FORCE_AFTER,
    GATE,
    deferred_for,
    run_gate,
)

# The scheduler (hostname s2) was recreated by this deploy; s1 was its old
# container. w1 is the worker.
BOX = (
    "active_api_slot() { echo green; }\n"
    "local_drain_hosts() {\n"
    "  printf 'w1 worker /p-worker\\ns2 scheduler /p-scheduler\\n'\n"
    "}\n"
)
BACKUP_LEASE = "job:active:scheduled-task:a1b2\\ttask=backup_daily host=s2"
# Leases appear only once the flag file exists, to model work starting
# after an earlier scan.
STUBS = (
    "deployment_services() { printf 'api\\nworker\\nscheduler\\nagent-worker\\n'; }\n"
    "registry_release_enabled() { return 1; }\n"
    "preconverge_worker() { echo PRECONVERGE_WORKER; }\n"
    'bounded_compose() { local a=("$@"); echo "COMPOSE ${a[*]:8}"; }\n'
    "restore_rollback_images() { printf 3; }\n"
    "DRAIN_CAP_SECONDS=900; DRAIN_POLL_SECONDS=0\n"
    "REMOTE=abcdef1234567890\nSTACK_CUTOVER_TIMEOUT_SECONDS=1\nHEALTH_WAIT_SECONDS=1\nWORKER_CUTOVER_TIMEOUT_SECONDS=1\n"
)


def leases_after(flag: Path, *lines: str) -> str:
    body = "".join(f"{line}\\n" for line in lines)
    return (
        "scan_drain_leases() {\n"
        f'  [ -f "{flag}" ] || return 0\n'
        f"  case \"$1\" in 'job:active:*') printf '{body}' ;; esac\n"
        "}\n"
    )


def test_backup_lease_holds_the_scheduler_at_the_gate(tmp_path: Path) -> None:
    flag = tmp_path / "running"
    flag.touch()
    result = run_gate(
        BOX + leases_after(flag, BACKUP_LEASE) + GATE,
        tmp_path,
    )
    assert result.returncode == 0, result.stderr
    assert "HELD=scheduler\n" in result.stdout
    assert "holding scheduler on the previous release" in result.stderr


def test_backup_started_after_the_gate_holds_the_scheduler_at_convergence(
    tmp_path: Path,
) -> None:
    flag = tmp_path / "running"
    result = run_gate(
        BOX
        + STUBS
        + leases_after(flag, BACKUP_LEASE)
        + "wait_for_deploy_drain\n"
        + f'touch "{flag}"\n'  # the backup fires during the migrations
        # Called as auto_deploy.sh calls it: in an && list.
        + 'converge_background_services && echo "HELD=$DRAIN_HELD_SERVICES"\n',
        tmp_path,
    )
    assert result.returncode == 0, result.stderr
    assert "scheduler: held on the previous release for leased work" in result.stderr
    assert "PRECONVERGE_WORKER" in result.stdout
    assert "COMPOSE worker agent-worker\n" in result.stdout
    assert "HELD=scheduler\n" in result.stdout
    # The partial-deploy clock starts so the force ceiling bounds the hold.
    assert (tmp_path / "deferred-since").read_text().strip().isdigit()


def test_rollback_after_a_failed_cutover_spares_the_running_backup(tmp_path: Path) -> None:
    flag = tmp_path / "running"
    result = run_gate(
        BOX
        + STUBS
        + leases_after(flag, BACKUP_LEASE)
        + "wait_for_deploy_drain\nconverge_background_services && echo CUTOVER\n"
        + 'echo "CONVERGED=${CONVERGE_SERVICES[*]}"\n'
        + f'touch "{flag}"\n'  # 03:00:24, while the API cutover runs
        + 'restore_background_services && echo "RESTORED=${CONVERGE_SERVICES[*]}"\n',
        tmp_path,
    )
    assert result.returncode == 0, result.stderr
    assert "CONVERGED=worker scheduler agent-worker" in result.stdout
    assert "scheduler: not rolled back; held for leased work" in result.stderr
    assert "RESTORED=worker agent-worker" in result.stdout
    # Converged with the scheduler, then restored without it.
    assert [line for line in result.stdout.splitlines() if line.startswith("COMPOSE")] == [
        "COMPOSE worker scheduler agent-worker",
        "COMPOSE worker agent-worker",
    ]


def test_rollback_restarts_nothing_when_leases_cannot_be_verified(tmp_path: Path) -> None:
    result = run_gate(
        BOX
        + STUBS
        + "scan_drain_leases() { return 1; }\n"
        + "DRAIN_DEFERRED_SINCE=$EPOCHSECONDS\nCONVERGE_SERVICES=(worker scheduler)\n"
        + "restore_background_services || echo SKIPPED\n",
        tmp_path,
    )
    assert "SKIPPED" in result.stdout
    assert "COMPOSE" not in result.stdout
    assert "rollback skipped" in result.stderr


def test_regate_maps_the_lease_to_a_container_this_deploy_recreated(tmp_path: Path) -> None:
    """Hostnames cached before the converge name containers that are gone."""
    flag = tmp_path / "running"
    flag.touch()
    result = run_gate(
        BOX
        + leases_after(flag, BACKUP_LEASE)
        + "DRAIN_LOCAL_HOSTS='s1 scheduler /p-scheduler'\nDRAIN_DEFERRED_SINCE=$EPOCHSECONDS\n"
        + 'refresh_drain_holds restore\necho "HELD=$DRAIN_HELD_SERVICES"\n',
        tmp_path,
    )
    assert result.returncode == 0, result.stderr
    assert "HELD=scheduler\n" in result.stdout


def test_regate_never_drops_an_earlier_hold(tmp_path: Path) -> None:
    result = run_gate(
        BOX
        + "scan_drain_leases() { return 0; }\n"
        + "DRAIN_HELD_SERVICES=worker\nDRAIN_DEFERRED_SINCE=$EPOCHSECONDS\n"
        + 'refresh_drain_holds converge\necho "HELD=$DRAIN_HELD_SERVICES"\n',
        tmp_path,
    )
    assert result.returncode == 0, result.stderr
    assert "HELD=worker\n" in result.stdout


HELD_TICK = (
    "DEPLOYED=abc\nAPI_REPLICAS=2\nSMOKE_SCRIPT=smoke\nLOG=/dev/null\n"
    "git() { echo abc; }\n"
    "snapshot_rollback_images() { :; }\n"
)


@pytest.mark.parametrize("backup_running", [True, False])
def test_held_scheduler_converges_once_the_backup_lease_ends(
    tmp_path: Path, backup_running: bool
) -> None:
    flag = tmp_path / "running"
    if backup_running:
        flag.touch()
    (tmp_path / "held-services").write_text("abc scheduler\n")
    (tmp_path / "deferred-since").write_text(f"{int(time.time()) - 120}\n")
    result = run_gate(
        BOX + STUBS + HELD_TICK + leases_after(flag, BACKUP_LEASE) + "converge_held_services\n",
        tmp_path,
    )
    assert result.returncode == 0, result.stderr
    if backup_running:
        assert "COMPOSE" not in result.stdout
        assert (tmp_path / "held-services").read_text() == "abc scheduler\n"
    else:
        assert "COMPOSE worker scheduler agent-worker\n" in result.stdout
        assert not (tmp_path / "held-services").exists()
        assert not (tmp_path / "deferred-since").exists()


def test_backup_lease_stops_holding_at_the_force_ceiling(tmp_path: Path) -> None:
    flag = tmp_path / "running"
    flag.touch()
    deferred_for(tmp_path, FORCE_AFTER + 1)
    result = run_gate(
        BOX + leases_after(flag, BACKUP_LEASE) + GATE,
        tmp_path,
    )
    assert result.returncode == 0, result.stderr
    assert "HELD=\n" in result.stdout
    assert "forced: scheduler restarts through job:active:scheduled-task:a1b2" in result.stderr
