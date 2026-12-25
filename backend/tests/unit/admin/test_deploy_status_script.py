"""Every release run reports its result, including one that stops early."""

import os
import subprocess
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[4]
LIBRARY = ROOT / "scripts/lib/deploy-status.sh"
OLD = 1_700_000_000


def git(repo: Path, *args: str, when: int | None = None) -> str:
    dates = {} if when is None else {"GIT_COMMITTER_DATE": f"{when} +0000"}
    return subprocess.check_output(
        ["git", "-C", str(repo), "-c", "user.name=T", "-c", "user.email=t@example.invalid", *args],
        text=True,
        env={**os.environ, **dates},
    ).strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    path = tmp_path / "repo"
    path.mkdir()
    git(path, "init", "-b", "main")
    for index, when in enumerate((OLD, OLD + 1_000, OLD + 2_000)):
        git(path, "commit", "--allow-empty", "-m", str(index), when=when)
    git(path, "update-ref", "refs/remotes/origin/main", "HEAD")
    return path


def finish(repo: Path, body: str, deployed: str, landed: int = OLD + 500) -> tuple[int, dict, str]:
    state = repo.parent
    marker = state / "deployed"
    marker.write_text(deployed + "\n")
    os.utime(marker, (landed, landed))
    status = state / "metrics/deploy.prom"
    script = (
        "set -euo pipefail\n"
        'log() { echo "$*" >>"$LOG"; }\n'
        f'source "{LIBRARY}"\n'
        "trap 'finish_deploy_run $?' EXIT\n" + body
    )
    result = subprocess.run(
        ["bash", "-c", script],
        env={
            **os.environ,
            "REPO": str(repo),
            "BRANCH": "main",
            "LOG": str(state / "log"),
            "DEPLOYED_SHA_FILE": str(marker),
            "DEPLOY_STATUS_FILE": str(status),
        },
        timeout=15,
    )
    metrics = {}
    for line in status.read_text().splitlines():
        if not line.startswith("#"):
            name, value = line.split()
            metrics[name.removeprefix("lodge_deploy_").removesuffix("_timestamp_seconds")] = int(
                value
            )
    log = state / "log"
    return result.returncode, metrics, log.read_text() if log.exists() else ""


def test_clean_run_records_success_quietly(repo: Path) -> None:
    before = int(time.time())
    code, metrics, log = finish(repo, "exit 0", git(repo, "rev-parse", "HEAD"))
    assert code == 0
    assert metrics["last_success"] >= before
    assert metrics["waiting_since"] == 0
    assert log == ""
    # node-exporter does not run as root.
    assert (repo.parent / "metrics/deploy.prom").stat().st_mode & 0o777 == 0o644


@pytest.mark.parametrize(
    "body", ["exit 3", "(exit 3)", "false_command() { return 3; }; false_command"]
)
def test_failed_run_is_logged_and_keeps_the_last_success(repo: Path, body: str) -> None:
    head = git(repo, "rev-parse", "HEAD")
    _, first, _ = finish(repo, "exit 0", head)
    code, metrics, log = finish(repo, body, head)
    assert code == 3
    assert metrics["last_success"] == first["last_success"]
    assert "stopped with exit code 3" in log


def test_first_run_ever_failing_reports_no_success(repo: Path) -> None:
    _, metrics, _ = finish(repo, "exit 1", git(repo, "rev-parse", "HEAD"))
    assert metrics["last_success"] == 0


def test_waiting_starts_at_the_oldest_unreleased_commit(repo: Path) -> None:
    _, metrics, _ = finish(repo, "exit 0", git(repo, "rev-parse", "HEAD~2"))
    assert metrics["waiting_since"] == OLD + 1_000


def test_a_release_that_landed_later_restarts_the_wait(repo: Path) -> None:
    _, metrics, _ = finish(repo, "exit 0", git(repo, "rev-parse", "HEAD~2"), landed=OLD + 1_500)
    assert metrics["waiting_since"] == OLD + 1_500


def test_unwritable_status_never_changes_the_result(repo: Path) -> None:
    (repo.parent / "metrics").write_text("a file where the directory belongs")
    with pytest.raises(NotADirectoryError):
        finish(repo, "exit 0", "none")
    assert "release alerts are blind" in (repo.parent / "log").read_text()


def test_auto_deploy_reports_from_the_lock_onward() -> None:
    source = (ROOT / "scripts/deploy/auto_deploy.sh").read_text()
    lock = source.index("acquire_deploy_lock || exit 0")
    trap = source.index("trap 'finish_deploy_run $?' EXIT")
    assert lock < trap < source.index("keyvault_runtime.py")
    compose = (ROOT / "infra/monitoring/compose.yml").read_text()
    assert "--collector.textfile.directory=/host/var/lib/lodge-metrics" in compose
