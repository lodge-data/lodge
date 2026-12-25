"""Exercise the shipped drain gate in Bash, including failure propagation."""

import shutil
import subprocess
import time
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

LIBRARY = Path(__file__).parents[4] / "scripts/lib/deploy-drain.sh"
CONVERGE = Path(__file__).parents[4] / "scripts/lib/deploy-converge.sh"
BLUE_GREEN = Path(__file__).parents[4] / "scripts/lib/api-blue-green.sh"
RESUMABLE_AFTER = 3600
FORCE_AFTER = 86400


def run_gate(body: str, state: Path | None = None) -> subprocess.CompletedProcess[str]:
    with TemporaryDirectory(prefix="lodge-drain-state-") as scratch:
        state = state or Path(scratch)
        prelude = (
            "set -euo pipefail\n"
            f'DRAIN_DEFERRED_SINCE_FILE="{state}/deferred-since"\n'
            f'DRAIN_HELD_SERVICES_FILE="{state}/held-services"\n'
            f'COMPOSE_PROJECT_NAME=p\nsource "{LIBRARY}"\nsource "{CONVERGE}"\n'
            f'source "{BLUE_GREEN}"\n'
            'log() { echo "$*" >&2; }\n'
        )
        return subprocess.run(
            ["bash", "-c", prelude + body],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )


# On-box containers: the worker (hostname w1), a warm API replica (a1) and an
# active one (a2). The cutover replaces only the warm slot.
BOX = (
    "active_api_slot() { echo green; }\n"
    "local_drain_hosts() {\n"
    "  printf 'w1 worker /p-worker\\na1 api /p-api-blue-1\\na2 api /p-api-green-1\\n'\n"
    "}\n"
)


def leases(*lines: str) -> str:
    """A scan returning ``key<TAB>value`` lines for job leases only."""
    body = "".join(f"{line}\\n" for line in lines)
    return f"scan_drain_leases() {{\n  case \"$1\" in 'job:active:*') printf '{body}' ;; esac\n}}\n"


def deferred_for(state: Path, seconds: int) -> None:
    (state / "deferred-since").write_text(f"{int(time.time()) - seconds}\n")


GATE = (
    "DRAIN_CAP_SECONDS=900; DRAIN_POLL_SECONDS=0\n"
    'wait_for_deploy_drain\necho "HELD=$DRAIN_HELD_SERVICES"\n'
)


@pytest.mark.parametrize("local", [True, False])
def test_lookup_error_never_authorizes_restart(local: bool) -> None:
    result = run_gate(
        f"runtime_service_enabled() {{ {'true' if local else 'false'}; }}\n"
        "docker() { return 23; }\n"
        "active_api_exec() { return 23; }\n"
        "DRAIN_CAP_SECONDS=0; DRAIN_POLL_SECONDS=0\n"
        "wait_for_deploy_drain\necho RESTART"
    )
    assert result.returncode != 0
    assert "RESTART" not in result.stdout
    assert "cannot verify active leases" in result.stderr


def test_later_success_cannot_mask_earlier_pattern_failure() -> None:
    # docker compose exec -T redis redis-cli --scan --pattern PATTERN
    result = run_gate(
        "runtime_service_enabled() { true; }\n"
        'docker() { if [ "$8" = first ]; then return 2; fi; }\n'
        "poll_drain_leases 0 0 restart classify_fleet_lease first second\necho RESTART"
    )
    assert result.returncode != 0
    assert "RESTART" not in result.stdout


def test_busy_timeout_defers_without_restart() -> None:
    result = run_gate(
        "scan_drain_leases() { echo job:active:customer; }\n"
        "DRAIN_CAP_SECONDS=0; DRAIN_POLL_SECONDS=0\n"
        "wait_for_deploy_drain\necho RESTART"
    )
    assert result.returncode != 0
    assert "RESTART" not in result.stdout
    assert "drain cap hit" in result.stderr


def test_successful_empty_scan_allows_restart() -> None:
    result = run_gate(
        "scan_drain_leases() { return 0; }\n"
        "DRAIN_CAP_SECONDS=0; DRAIN_POLL_SECONDS=0\n"
        "wait_for_deploy_drain\necho RESTART"
    )
    assert result.returncode == 0, result.stderr
    assert "RESTART" in result.stdout


def test_waits_until_customer_work_releases_lease(tmp_path: Path) -> None:
    lease = tmp_path / "lease"
    lease.touch()
    result = run_gate(
        f'scan_drain_leases() {{ if [ -f "{lease}" ]; then echo active; fi; }}\n'
        f'(sleep 0.1; rm "{lease}"; echo FINISHED) &\n'
        'poll_drain_leases 3 0.05 restart classify_fleet_lease "job:active:*"\n'
        "echo RESTART\nwait"
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == ["FINISHED", "RESTART"]


def test_real_redis_busy_and_unreachable_never_restart() -> None:
    """Exercise the local-Redis transport, not just an overridden scan helper."""
    server = shutil.which("redis-server")
    client = shutil.which("redis-cli")
    if not server or not client:
        pytest.skip("requires host-native redis-server and redis-cli")
    # macOS Unix sockets have a shorter path limit than pytest's temp roots.
    directory = TemporaryDirectory(prefix="lodge-drain-", dir="/tmp")
    socket = Path(directory.name) / "redis.sock"
    process = subprocess.Popen(
        [server, "--port", "0", "--unixsocket", str(socket), "--save", "", "--appendonly", "no"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        deadline = time.monotonic() + 3
        while not socket.exists():
            assert process.poll() is None, "Redis exited before socket creation"
            assert time.monotonic() < deadline, "Redis socket not ready"
            time.sleep(0.01)
        subprocess.run(
            [client, "-s", str(socket), "SET", "job:active:test", "customer"],
            check=True,
            capture_output=True,
        )
        body = (
            "runtime_service_enabled() { return 0; }\n"
            f'docker() {{ shift 5; "{client}" -s "{socket}" "$@"; }}\n'
            "DRAIN_CAP_SECONDS=0; DRAIN_POLL_SECONDS=0\n"
            "wait_for_deploy_drain\necho RESTART"
        )
        busy = run_gate(body)
        assert busy.returncode != 0
        assert "drain cap hit" in busy.stderr
        assert "RESTART" not in busy.stdout
        subprocess.run(
            [client, "-s", str(socket), "DEL", "job:active:test"],
            check=True,
            capture_output=True,
        )
        clear = run_gate(body)
        assert clear.returncode == 0, clear.stderr
        assert "RESTART" in clear.stdout
        subprocess.run(
            [
                client,
                "-s",
                str(socket),
                "SET",
                "job:active:branch",
                "run=r1 host=w1 resume=handoff",
            ],
            check=True,
            capture_output=True,
        )
        attributed = run_gate(
            BOX + body.replace("echo RESTART", 'echo "HELD=$DRAIN_HELD_SERVICES"')
        )
        assert attributed.returncode == 0, attributed.stderr
        assert "HELD=worker" in attributed.stdout
        process.terminate()
        process.wait(timeout=3)
        unavailable = run_gate(body)
        assert unavailable.returncode != 0
        assert "cannot verify active leases" in unavailable.stderr
        assert "RESTART" not in unavailable.stdout
    finally:
        if process.poll() is None:
            process.terminate()
            process.wait(timeout=3)
        directory.cleanup()


def test_attributed_lease_holds_only_the_service_running_it(tmp_path: Path) -> None:
    result = run_gate(BOX + leases("job:active:project-branch:a\trun=r1 host=w1") + GATE, tmp_path)
    # No wait: every other service restarts now, the worker is held.
    assert result.returncode == 0, result.stderr
    assert "HELD=worker" in result.stdout
    assert "holding worker on the previous release" in result.stderr
    assert (tmp_path / "deferred-since").read_text().strip().isdigit()


@pytest.mark.parametrize("age", [120, FORCE_AFTER + 1])
def test_fleet_held_lease_holds_nothing_on_the_box(tmp_path: Path, age: int) -> None:
    deferred_for(tmp_path, age)
    result = run_gate(
        BOX + leases("job:active:materialize:a\tmapping=m host=replica-9") + GATE, tmp_path
    )
    assert result.returncode == 0, result.stderr
    assert "HELD=\n" in result.stdout
    # Not ours to override either: no restart decision names it.
    assert "restarts through" not in result.stderr
    # A full convergence ends the partial-deploy clock.
    assert not (tmp_path / "deferred-since").exists()


@pytest.mark.parametrize(
    ("value", "held"),
    [
        ("1", "api"),  # an API image from before attribution
        ("host=a1", "api"),  # on the warm slot the cutover replaces
        ("host=a2", ""),  # on the active slot, which the cutover keeps
    ],
)
def test_agent_turn_holds_the_api_only_on_the_replaced_slot(
    tmp_path: Path, value: str, held: str
) -> None:
    result = run_gate(
        BOX + "scan_drain_leases() {\n" + f"  printf 'run:active:c1\\t{value}\\n'\n" + "}\n" + GATE,
        tmp_path,
    )
    assert result.returncode == 0, result.stderr
    assert f"HELD={held}\n" in result.stdout


def test_held_services_are_deduplicated_and_sorted(tmp_path: Path) -> None:
    result = run_gate(
        BOX
        + leases(
            "job:active:a:1\tx host=w1", "job:active:b:2\ty host=a1", "job:active:c:3\tz host=w1"
        )
        + GATE,
        tmp_path,
    )
    assert "HELD=api worker" in result.stdout


@pytest.mark.parametrize(
    ("age", "resumable", "held", "decision"),
    [
        (RESUMABLE_AFTER - 60, True, "worker", None),
        (RESUMABLE_AFTER + 1, True, "", "handoff: worker restarts through"),
        (RESUMABLE_AFTER + 1, False, "worker", None),
        (FORCE_AFTER + 1, False, "", "forced: worker restarts through"),
    ],
)
def test_ceilings_bound_how_long_a_lease_holds(
    tmp_path: Path, age: int, resumable: bool, held: str, decision: str | None
) -> None:
    deferred_for(tmp_path, age)
    value = "run=r1 host=w1" + (" resume=handoff" if resumable else "")
    result = run_gate(BOX + leases(f"job:active:project-branch:a\t{value}") + GATE, tmp_path)
    assert result.returncode == 0, result.stderr
    assert f"HELD={held}\n" in result.stdout
    if decision:
        assert decision in result.stderr
        assert "job:active:project-branch:a" in result.stderr
    else:
        assert "restarts through" not in result.stderr


def test_unattributed_lease_defers_until_force_ceiling(tmp_path: Path) -> None:
    body = BOX + leases("job:active:legacy:a\trun=r1") + GATE.replace("900", "0")
    busy = run_gate(body, tmp_path)
    assert busy.returncode != 0
    assert "drain cap hit with 1 active lease(s) before restart" in busy.stderr
    assert "HELD=" not in busy.stdout
    # A deferred deploy starts the clock the force ceiling counts against.
    assert (tmp_path / "deferred-since").read_text().strip().isdigit()
    deferred_for(tmp_path, FORCE_AFTER + 1)
    forced = run_gate(body, tmp_path)
    assert forced.returncode == 0, forced.stderr
    assert "forced: * restarts through job:active:legacy:a" in forced.stderr


def test_unmappable_holder_never_authorizes_restart() -> None:
    result = run_gate(
        "local_drain_hosts() { return 3; }\n"
        + leases("job:active:project-branch:a\trun=r1 host=w1")
        + GATE
    )
    assert result.returncode != 0
    assert "cannot map lease holders" in result.stderr
    assert "HELD=" not in result.stdout


@pytest.mark.parametrize(("host", "blocks"), [("w1", False), ("replica-9", True)])
def test_fleet_gate_ignores_leases_held_on_the_box(host: str, blocks: bool) -> None:
    result = run_gate(
        BOX
        + leases(f"job:active:project-branch:a\trun=r1 host={host}")
        + "poll_drain_leases 0 0 fleet classify_fleet_lease 'job:active:*'\necho ROLL"
    )
    assert ("ROLL" in result.stdout) is not blocks
    assert ("drain cap hit" in result.stderr) is blocks


HELD_TICK = (
    "DEPLOYED=abc\nAPI_REPLICAS=2\nSMOKE_SCRIPT=smoke\nLOG=/dev/null\n"
    'git() { if [ "$1" = checkout ]; then echo "$3" > "${CHECKED_OUT:-/dev/null}"; '
    'CHECKOUT=$3; return 0; fi; echo "${CHECKOUT:-abc}"; }\n'
    "registry_release_enabled() { return 1; }\n"
    "snapshot_rollback_images() { :; }\n"
    "converge_background_services() { echo CONVERGED; }\n"
    "restore_background_services() { echo RESTORED; }\n"
    "blue_green_replace_api() { echo API_CUTOVER; }\n"
)


def test_held_services_converge_once_their_leases_clear(tmp_path: Path) -> None:
    (tmp_path / "held-services").write_text("abc api worker\n")
    result = run_gate(
        HELD_TICK
        + "wait_for_deploy_drain() { DRAIN_HELD_SERVICES=worker; }\n"
        + "converge_held_services\n",
        tmp_path,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.split() == ["CONVERGED", "API_CUTOVER"]
    assert (tmp_path / "held-services").read_text() == "abc worker\n"

    cleared = run_gate(
        HELD_TICK + "wait_for_deploy_drain() { DRAIN_HELD_SERVICES=; }\nconverge_held_services\n",
        tmp_path,
    )
    assert cleared.stdout.split() == ["CONVERGED"]
    assert not (tmp_path / "held-services").exists()


def test_held_services_stay_put_while_still_held(tmp_path: Path) -> None:
    (tmp_path / "held-services").write_text("abc worker\n")
    result = run_gate(
        HELD_TICK + "wait_for_deploy_drain() { DRAIN_HELD_SERVICES=worker; }\n"
        "converge_held_services\n",
        tmp_path,
    )
    assert result.returncode == 0, result.stderr
    assert "CONVERGED" not in result.stdout
    assert (tmp_path / "held-services").read_text() == "abc worker\n"


def test_held_services_wait_for_a_release_other_than_the_one_that_held_them(
    tmp_path: Path,
) -> None:
    (tmp_path / "held-services").write_text("old worker\n")
    result = run_gate(
        HELD_TICK + "wait_for_deploy_drain() { DRAIN_HELD_SERVICES=; }\nconverge_held_services\n",
        tmp_path,
    )
    assert result.returncode == 0, result.stderr
    assert "CONVERGED" not in result.stdout
    assert (tmp_path / "held-services").read_text() == "old worker\n"


def test_held_services_converge_after_selection_moved_the_checkout_to_main(
    tmp_path: Path,
) -> None:
    """Main's tip has no complete release; the checkout sits there every tick.

    Held services used to wait for the next release, so a failed newest build
    kept the worker on the old release indefinitely after its lease cleared.
    """
    (tmp_path / "held-services").write_text("abc worker\n")
    result = run_gate(
        f"CHECKOUT=tip\nCHECKED_OUT={tmp_path / 'checked-out'}\n"
        + HELD_TICK
        + "wait_for_deploy_drain() { DRAIN_HELD_SERVICES=; }\nconverge_held_services\n",
        tmp_path,
    )
    assert result.returncode == 0, result.stderr
    assert (tmp_path / "checked-out").read_text() == "abc\n"
    assert result.stdout.split() == ["CONVERGED"]
    assert not (tmp_path / "held-services").exists()


def test_convergence_skips_held_services() -> None:
    result = run_gate(
        "deployment_services() { printf 'api\\nworker\\nscheduler\\nagent-worker\\n'; }\n"
        "registry_release_enabled() { return 1; }\n"
        "DRAIN_HELD_SERVICES='agent-worker worker'\n"
        'select_converge_services\necho "SERVICES=${CONVERGE_SERVICES[*]} WORKER=$WORKER_CONVERGES"'
    )
    assert result.returncode == 0, result.stderr
    assert "SERVICES=scheduler WORKER=0" in result.stdout


@pytest.mark.parametrize(
    ("running_parent", "expected"),
    [("", "SERVICES=worker WORKER=1"), ("lodge-runtime.slice", "SERVICES= WORKER=0")],
)
def test_convergence_applies_changed_cgroup_even_when_image_is_unchanged(
    running_parent: str, expected: str
) -> None:
    result = run_gate(
        "deployment_services() { echo worker; }\n"
        "registry_release_enabled() { return 0; }\n"
        "DRAIN_HELD_SERVICES=\n"
        f'RUNNING_PARENT="{running_parent}"\n'
        """
docker() {
  case "$1 $2" in
    'compose config') echo '{"services":{"worker":'
      echo '{"image":"image","cgroup_parent":"lodge-runtime.slice"}}}' ;;
    'compose ps') echo worker-id ;;
    'image inspect') echo image-id ;;
    'inspect --format')
      if [ "$3" = '{{.Image}}' ]; then echo image-id; else echo "$RUNNING_PARENT"; fi ;;
  esac
}
select_converge_services
echo "SERVICES=${CONVERGE_SERVICES[*]} WORKER=$WORKER_CONVERGES"
"""
    )
    assert result.returncode == 0, result.stderr
    assert expected in result.stdout
