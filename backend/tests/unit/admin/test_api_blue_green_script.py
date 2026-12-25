import os
import subprocess
from pathlib import Path

LIBRARY = Path(__file__).parents[4] / "scripts" / "lib" / "api-blue-green.sh"


def test_named_slot_containers_survive_daemon_restart() -> None:
    assert "docker update --restart unless-stopped" in LIBRARY.read_text()


def _run(tmp_path: Path, body: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "TMP": str(tmp_path), "LIBRARY": str(LIBRARY)}
    return subprocess.run(
        [
            "bash",
            "-c",
            f"""
set -euo pipefail
LOG="$TMP/deploy.log"
COMPOSE_PROJECT_NAME=lodge
HEALTH_WAIT_SECONDS=5
LODGE_NGINX_RUNTIME_DIR="$TMP/runtime"
API_SLOT_FILE="$TMP/slot"
log() {{ echo "$*" >> "$TMP/events"; }}
smoke_passes() {{ smoke "$@"; }}
source "$LIBRARY"
api_staging_preflight() {{ return 0; }}
{body}
""",
        ],
        check=False,
        capture_output=True,
        env=env,
        text=True,
    )


def test_failed_candidate_never_reaches_nginx(tmp_path: Path) -> None:
    result = _run(
        tmp_path,
        """
docker() {
  if [ "$1 $2 $3 $4 $5" = "compose ps --status running -q" ]; then return 0; fi
  return 0
}
start_candidate_slot() { echo start >> "$TMP/events"; return 1; }
remove_slot_containers() { echo remove >> "$TMP/events"; }
reload_api_route() { echo reload >> "$TMP/events"; }
blue_green_replace_api 2 smoke-script lodge.test
""",
    )

    assert result.returncode != 0
    events = (tmp_path / "events").read_text().splitlines()
    assert events == ["start", "remove"]
    assert not (tmp_path / "slot").exists()


def test_smoke_failure_restores_route_and_frontend(tmp_path: Path) -> None:
    result = _run(
        tmp_path,
        """
docker() {
  case "$1" in
    compose)
      if [ "$2 $3 $4 $5" = "ps --status running -q" ]; then echo old-container; fi
      return 0
      ;;
    inspect)
      if [ "$2" = "--format" ]; then echo sha256:old; fi
      return 0
      ;;
  esac
  return 0
}
start_candidate_slot() { echo start >> "$TMP/events"; }
soak_candidate_slot() { echo soak >> "$TMP/events"; }
write_containers_upstream() { mkdir -p "$TMP/runtime"; echo previous > "$1"; }
write_slot_upstream() {
  mkdir -p "$TMP/runtime"
  echo candidate > "$3"
  echo write >> "$TMP/events"
}
reload_api_route() { echo reload >> "$TMP/events"; }
restore_previous_api_route() { echo restore-route >> "$TMP/events"; }
restore_frontend_from_image() { echo "restore-frontend:$1" >> "$TMP/events"; }
remove_slot_containers() { echo remove >> "$TMP/events"; }
smoke() { echo smoke >> "$TMP/events"; return 1; }
mkdir -p "$TMP/runtime"
echo previous > "$TMP/runtime/api-upstream.conf"
blue_green_replace_api 2 smoke-script lodge.test
""",
    )

    assert result.returncode != 0
    events = (tmp_path / "events").read_text().splitlines()
    assert events.index("write") < events.index("reload") < events.index("smoke")
    assert "restore-route" in events
    assert "restore-frontend:sha256:old" in events
    assert events[-1] == "remove"
    assert not (tmp_path / "slot").exists()


def test_success_records_slot_only_after_public_smoke(tmp_path: Path) -> None:
    result = _run(
        tmp_path,
        """
docker() {
  case "$1" in
    compose)
      if [ "$2 $3 $4 $5" = "ps --status running -q" ]; then echo old-container; fi
      return 0
      ;;
    inspect)
      if [ "$2" = "--format" ]; then echo sha256:old; fi
      return 0
      ;;
    stop|rm) echo "$1-old" >> "$TMP/events" ;;
  esac
  return 0
}
start_candidate_slot() { echo start >> "$TMP/events"; }
soak_candidate_slot() { echo soak >> "$TMP/events"; }
write_containers_upstream() { mkdir -p "$TMP/runtime"; echo previous > "$1"; }
write_slot_upstream() {
  mkdir -p "$TMP/runtime"
  echo candidate > "$3"
  echo write >> "$TMP/events"
}
reload_api_route() { echo reload >> "$TMP/events"; }
smoke() { echo smoke >> "$TMP/events"; }
mkdir -p "$TMP/runtime"
echo previous > "$TMP/runtime/api-upstream.conf"
blue_green_replace_api 2 smoke-script lodge.test
echo "slot:$(cat "$TMP/slot")" >> "$TMP/events"
""",
    )

    assert result.returncode == 0, result.stderr
    events = (tmp_path / "events").read_text().splitlines()
    assert events.index("smoke") < events.index("slot:blue")


def test_upstream_keeps_selected_identity_and_rejects_config_injection(tmp_path: Path) -> None:
    result = _run(
        tmp_path,
        r"""
docker() { echo 172.23.0.5; }
write_containers_upstream "$API_UPSTREAM_FILE" lodge-api-green-1 lodge-api-green-2
cp "$API_UPSTREAM_FILE" "$TMP/valid-route"
if write_containers_upstream "$API_UPSTREAM_FILE" 'replica; server attacker'; then
  exit 1
fi
cmp "$API_UPSTREAM_FILE" "$TMP/valid-route"
""",
    )
    assert result.returncode == 0, result.stderr
    route = (tmp_path / "valid-route").read_text()
    assert "server lodge-api-green-1:8000 resolve " in route
    assert "server lodge-api-green-2:8000 resolve " in route
    assert "172.23.0.5" not in route
    assert "server api:" not in route


def test_route_reload_signals_nginx_inside_the_container(tmp_path: Path) -> None:
    # A Docker-API signal (`docker kill --signal HUP`) marks the container
    # manually stopped, so `unless-stopped` would skip it on a daemon restart.
    result = _run(
        tmp_path,
        """
docker() { printf '%s\\n' "$*" >> "$TMP/docker"; }
reload_api_route
""",
    )

    assert result.returncode == 0, result.stderr
    assert (tmp_path / "docker").read_text().splitlines() == [
        "exec lodge-nginx nginx -t -c /etc/lodge-nginx/nginx.conf",
        "exec lodge-nginx nginx -c /etc/lodge-nginx/nginx.conf -s reload",
    ]


def test_route_reload_reports_a_failed_reload(tmp_path: Path) -> None:
    result = _run(
        tmp_path,
        """
docker() { case "$*" in *"-s reload"*) return 1 ;; esac; }
reload_api_route
""",
    )

    assert result.returncode != 0


# The active blue slot has two running replicas and two exited ones left by an
# earlier 4-replica release.
STALE_ACTIVE_SLOT = """
echo blue > "$API_SLOT_FILE"
docker() {
  case "$1" in
    ps)
      if [[ " $* " == *" -a "* ]]; then
        printf 'lodge-api-blue-1\\nlodge-api-blue-2\\nlodge-api-blue-3\\nlodge-api-blue-4\\n'
      elif [[ " $* " == *" status=running "* ]]; then
        printf 'lodge-api-blue-1\\nlodge-api-blue-2\\n'
      fi
      ;;
    inspect)
      case "${*: -1}" in
        lodge-api-blue-3|lodge-api-blue-4) echo '' ;;
        *) echo 172.23.0.5 ;;
      esac
      ;;
  esac
  return 0
}
"""


def test_slot_listing_separates_running_from_exited_replicas(tmp_path: Path) -> None:
    result = _run(
        tmp_path,
        STALE_ACTIVE_SLOT
        + """
echo "running:$(running_slot_container_names blue | paste -sd, -)"
echo "existing:$(existing_slot_container_names blue | paste -sd, -)"
""",
    )
    assert result.returncode == 0, result.stderr
    assert "running:lodge-api-blue-1,lodge-api-blue-2\n" in result.stdout
    assert (
        "existing:lodge-api-blue-1,lodge-api-blue-2,lodge-api-blue-3,lodge-api-blue-4\n"
        in result.stdout
    )


def test_active_container_prefers_a_healthy_replica(tmp_path: Path) -> None:
    result = _run(
        tmp_path,
        """
echo blue > "$API_SLOT_FILE"
docker() {
  case "$1" in
    ps)
      if [[ " $* " == *" health=healthy "* ]]; then
        printf 'lodge-api-blue-3\\n'
      elif [[ " $* " == *" status=running "* ]]; then
        printf 'lodge-api-blue-1\\nlodge-api-blue-3\\n'
      else
        printf 'lodge-api-blue-1\\nlodge-api-blue-2\\nlodge-api-blue-3\\n'
      fi
      ;;
    exec) echo "exec:$2" ;;
  esac
  return 0
}
echo "active:$(active_api_container)"
active_api_exec true
""",
    )
    assert result.returncode == 0, result.stderr
    assert "active:lodge-api-blue-3\n" in result.stdout
    assert "exec:lodge-api-blue-3\n" in result.stdout


def test_active_container_falls_back_to_a_running_replica(tmp_path: Path) -> None:
    result = _run(
        tmp_path,
        """
echo blue > "$API_SLOT_FILE"
docker() {
  case "$1" in
    ps)
      if [[ " $* " == *" health=healthy "* ]]; then
        :
      elif [[ " $* " == *" status=running "* ]]; then
        printf 'lodge-api-blue-2\\n'
      else
        printf 'lodge-api-blue-1\\nlodge-api-blue-2\\n'
      fi
      ;;
  esac
  return 0
}
echo "active:$(active_api_container)"
""",
    )
    assert result.returncode == 0, result.stderr
    assert "active:lodge-api-blue-2\n" in result.stdout


def test_exited_replicas_of_the_active_slot_never_reach_the_previous_route(
    tmp_path: Path,
) -> None:
    result = _run(
        tmp_path,
        STALE_ACTIVE_SLOT
        + """
start_candidate_slot() { echo start >> "$TMP/events"; }
soak_candidate_slot() { echo soak >> "$TMP/events"; }
write_slot_upstream() { echo candidate > "$3"; echo write >> "$TMP/events"; }
reload_api_route() { echo reload >> "$TMP/events"; }
connect_metrics_containers() { :; }
disconnect_metrics_containers() { echo "disconnect:$*" >> "$TMP/events"; }
stop_api_containers() { echo "stop:$*" >> "$TMP/events"; }
smoke() { echo smoke >> "$TMP/events"; }
blue_green_replace_api 2 smoke-script lodge.test
""",
    )
    assert result.returncode == 0, result.stderr
    previous = (tmp_path / "runtime" / "api-upstream.previous.conf").read_text()
    assert "server lodge-api-blue-1:8000" in previous
    assert "server lodge-api-blue-2:8000" in previous
    assert "blue-3" not in previous and "blue-4" not in previous
    events = (tmp_path / "events").read_text().splitlines()
    assert "disconnect:lodge-api-blue-1 lodge-api-blue-2" in events
    assert (tmp_path / "slot").read_text().strip() == "green"


def test_route_capture_failure_is_distinct_and_cleans_up_the_candidate(tmp_path: Path) -> None:
    result = _run(
        tmp_path,
        """
echo blue > "$API_SLOT_FILE"
running_slot_container_names() { echo lodge-api-blue-1; }
docker() { return 0; }
start_candidate_slot() { echo start >> "$TMP/events"; }
soak_candidate_slot() { echo soak >> "$TMP/events"; }
write_containers_upstream() { return 1; }
reload_api_route() { echo reload >> "$TMP/events"; }
remove_slot_containers() { echo "remove:$1" >> "$TMP/events"; }
status=0
blue_green_replace_api 2 smoke-script lodge.test || status=$?
echo "status:$status" >> "$TMP/events"
""",
    )
    assert result.returncode == 0, result.stderr
    events = (tmp_path / "events").read_text().splitlines()
    assert events == ["start", "soak", "remove:green", "status:2"]


CONVERGE = LIBRARY.parent / "deploy-converge.sh"


def _cutover(tmp_path: Path, api_status: int) -> list[str]:
    result = _run(
        tmp_path,
        f"""
source "{CONVERGE}"
API_REPLICAS=2
REMOTE=abcdef1234567890
blue_green_replace_api() {{ echo cutover >> "$TMP/events"; return {api_status}; }}
restore_background_services() {{ echo restore >> "$TMP/events"; }}
cutover_api smoke-script || echo failed >> "$TMP/events"
""",
    )
    assert result.returncode == 0, result.stderr
    return (tmp_path / "events").read_text().splitlines()


def test_route_switch_failure_leaves_background_services_on_the_release(
    tmp_path: Path,
) -> None:
    """Restoring them made every 2-minute retry restart the scheduler and worker."""
    assert _cutover(tmp_path, 2) == [
        "cutover",
        "DEPLOY UNHEALTHY at abcdef1234 -- api route switch failed before the candidate served;"
        " previous route remains active and background services stay on this release",
        "failed",
    ]


def test_candidate_failure_rolls_background_services_back(tmp_path: Path) -> None:
    events = _cutover(tmp_path, 1)
    assert events[0] == "cutover"
    assert "api candidate failed" in events[1]
    assert events[2:] == ["restore", "failed"]


def test_successful_cutover_restores_nothing(tmp_path: Path) -> None:
    assert _cutover(tmp_path, 0) == ["cutover"]


def test_uncontained_candidate_never_reaches_the_route(tmp_path: Path) -> None:
    result = _run(
        tmp_path,
        """
RUNTIME_MODE=azure-consumption
api_slot_is_quiet() { :; }
docker() { return 0; }
start_candidate_slot() { echo start >> "$TMP/events"; }
soak_candidate_slot() { echo soak >> "$TMP/events"; }
runtime_api_candidates_are_contained() { echo verify >> "$TMP/events"; return 1; }
remove_slot_containers() { echo remove >> "$TMP/events"; }
write_slot_upstream() { echo route >> "$TMP/events"; }
reload_api_route() { :; }
connect_metrics_containers() { :; }
disconnect_metrics_containers() { :; }
smoke() { :; }
blue_green_replace_api 2 smoke-script lodge.test
""",
    )
    assert result.returncode != 0
    assert (tmp_path / "events").read_text().splitlines() == ["start", "soak", "verify", "remove"]
    assert not (tmp_path / "slot").exists()


def test_busy_slot_is_not_removed_or_reused(tmp_path: Path) -> None:
    result = _run(
        tmp_path,
        """
RUNTIME_MODE=azure-consumption
api_slot_is_quiet() { echo verify >> "$TMP/events"; return 1; }
start_candidate_slot() { echo start >> "$TMP/events"; }
remove_slot_containers() { echo remove >> "$TMP/events"; }
blue_green_replace_api 2 smoke-script lodge.test
""",
    )
    assert result.returncode != 0
    assert (tmp_path / "events").read_text().splitlines() == ["verify"]


def test_slot_inspection_failure_is_not_an_empty_slot(tmp_path: Path) -> None:
    result = _run(
        tmp_path,
        """
docker() { return 1; }
if running_slot_container_names blue; then exit 1; fi
""",
    )
    assert result.returncode == 0, result.stderr


def test_failed_legacy_retirement_keeps_the_new_route(tmp_path: Path) -> None:
    events = _cutover(tmp_path, 3)
    assert events[0] == "cutover"
    assert "new API route is active" in events[1]
    assert events[-1] == "failed"
    assert "restore" not in events


def test_retirement_failure_leaves_the_new_slot_selected(tmp_path: Path) -> None:
    result = _run(
        tmp_path,
        """
RUNTIME_MODE=azure-consumption
api_slot_is_quiet() { :; }
echo blue > "$API_SLOT_FILE"
running_slot_container_names() { echo lodge-api-blue-1; }
docker() { if [ "$1" = inspect ]; then echo old-image; fi; return 0; }
start_candidate_slot() { :; }
soak_candidate_slot() { :; }
runtime_api_candidates_are_contained() { :; }
write_containers_upstream() { echo old > "$1"; }
write_slot_upstream() { echo new > "$3"; }
reload_api_route() { :; }
connect_metrics_containers() { :; }
disconnect_metrics_containers() { :; }
retire_uncontained_api_replicas() { return 1; }
restore_previous_api_route() { echo restore >> "$TMP/events"; }
remove_slot_containers() { echo remove >> "$TMP/events"; }
smoke() { :; }
status=0
blue_green_replace_api 2 smoke-script lodge.test || status=$?
echo "status:$status slot:$(cat "$API_SLOT_FILE") route:$(cat "$API_UPSTREAM_FILE")"
""",
    )
    assert result.returncode == 0, result.stderr
    assert "status:3 slot:green route:new" in result.stdout
    events = (tmp_path / "events").read_text().splitlines()
    assert "restore" not in events and "remove" not in events


def test_cutover_stops_the_previous_generation_but_keeps_it(tmp_path: Path) -> None:
    # A running standby would double API memory.
    result = _run(
        tmp_path,
        'echo blue > "$API_SLOT_FILE"\n'
        + """
stop_api_containers() { echo "stop:$*" >> "$TMP/events"; }
start_candidate_slot() { :; }
soak_candidate_slot() { :; }
write_containers_upstream() { echo upstream > "$1"; }
write_slot_upstream() { echo candidate > "$3"; }
reload_api_route() { :; }
connect_metrics_containers() { :; }
disconnect_metrics_containers() { :; }
smoke() { :; }
docker() { return 0; }
running_slot_container_names() { printf 'lodge-api-%s-1\\nlodge-api-%s-2\\n' "$1" "$1"; }
blue_green_replace_api 2 smoke-script lodge.test
""",
    )
    assert result.returncode == 0, result.stderr
    events = (tmp_path / "events").read_text().splitlines()
    assert "stop:lodge-api-blue-1 lodge-api-blue-2" in events
    assert not any(line.startswith("rm") for line in events)
    assert (tmp_path / "slot").read_text().strip() == "green"


def test_tick_stops_a_running_inactive_slot(tmp_path: Path) -> None:
    result = _run(
        tmp_path,
        'echo green > "$API_SLOT_FILE"\n'
        + """
running_slot_container_names() { printf 'lodge-api-%s-1\\nlodge-api-%s-2\\n' "$1" "$1"; }
stop_api_containers() { echo "stop:$*" >> "$TMP/events"; }
park_inactive_api_slot
""",
    )
    assert result.returncode == 0, result.stderr
    events = (tmp_path / "events").read_text().splitlines()
    assert "stop:lodge-api-blue-1 lodge-api-blue-2" in events
    assert not any("green" in line for line in events if line.startswith("stop:"))


def test_tick_leaves_the_standby_alone_when_the_active_slot_is_down(tmp_path: Path) -> None:
    result = _run(
        tmp_path,
        'echo green > "$API_SLOT_FILE"\n'
        + """
running_slot_container_names() { [ "$1" = blue ] && printf 'lodge-api-blue-1\\n'; return 0; }
stop_api_containers() { echo "stop:$*" >> "$TMP/events"; }
park_inactive_api_slot
""",
    )
    assert result.returncode == 0, result.stderr
    events = (tmp_path / "events").read_text()
    assert "stop:" not in events
    assert "has no running containers" in events


def test_rollback_starts_the_stopped_generation_and_stops_the_one_it_left(
    tmp_path: Path,
) -> None:
    result = _run(
        tmp_path,
        'echo green > "$API_SLOT_FILE"\n'
        + """
existing_slot_container_names() { printf 'lodge-api-%s-1\\nlodge-api-%s-2\\n' "$1" "$1"; }
running_slot_container_names() { printf 'lodge-api-%s-1\\nlodge-api-%s-2\\n' "$1" "$1"; }
docker() {
  case "$1" in
    start) echo "start:${*:2}" >> "$TMP/events" ;;
    inspect) echo sha256:image ;;
  esac
  return 0
}
wait_for_candidate() { echo "ready:$1" >> "$TMP/events"; }
write_containers_upstream() { echo upstream > "$1"; }
reload_api_route() { :; }
restore_frontend_from_image() { :; }
connect_metrics_containers() { :; }
disconnect_metrics_containers() { :; }
stop_api_containers() { echo "stop:$*" >> "$TMP/events"; }
smoke() { :; }
mkdir -p "$TMP/runtime"; echo current > "$TMP/runtime/api-upstream.conf"
rollback_api_slot 2 smoke-script lodge.test
""",
    )
    assert result.returncode == 0, result.stderr
    events = (tmp_path / "events").read_text().splitlines()
    start = events.index("start:lodge-api-blue-1 lodge-api-blue-2")
    assert events.index("ready:lodge-api-blue-2") > start
    assert events.index("stop:lodge-api-green-1 lodge-api-green-2") > start
    assert (tmp_path / "slot").read_text().strip() == "blue"


def test_rollback_to_a_missing_generation_fails_without_touching_the_route(
    tmp_path: Path,
) -> None:
    result = _run(
        tmp_path,
        'echo green > "$API_SLOT_FILE"\n'
        + """
existing_slot_container_names() { return 0; }
running_slot_container_names() { [ "$1" = green ] && printf 'lodge-api-green-1\\n'; return 0; }
write_containers_upstream() { echo "route-written" >> "$TMP/events"; }
rollback_api_slot 2 smoke-script lodge.test
""",
    )
    assert result.returncode != 0
    events = (tmp_path / "events").read_text()
    assert "is missing or did not become ready" in events
    assert "route-written" not in events
    assert (tmp_path / "slot").read_text().strip() == "green"
