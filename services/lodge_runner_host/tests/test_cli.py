"""CLI validation, token handling, logging redaction, and child environment."""

from __future__ import annotations

import logging
import sys
from pathlib import Path

import httpx
import pytest

from lodge_runner_host.__main__ import main
from lodge_runner_host.claim import Lease
from lodge_runner_host.execution import child_environment, parse_progress_line
from lodge_runner_host.logs import configure_logging, get_logger, redact
from lodge_runner_host.tests.fakes import BASE_URL, LABEL, TOKEN, FakeLodge, make_config


def _token_file(tmp_path: Path, mode: int = 0o600, content: str = TOKEN) -> Path:
    path = tmp_path / "token"
    path.write_text(content + "\n")
    path.chmod(mode)
    return path


def _argv(tmp_path: Path, *extra: str) -> list[str]:
    return [
        "--url",
        BASE_URL,
        "--label",
        LABEL,
        "--env",
        f"{LABEL}={sys.executable}",
        "--workdir",
        str(tmp_path / "work"),
        "--once",
        *extra,
    ]


def test_main_runs_once_with_token_file(fake: FakeLodge, tmp_path: Path) -> None:
    token = _token_file(tmp_path)
    code = main(_argv(tmp_path, "--token-file", str(token)), environ={}, transport=fake.transport())
    assert code == 0
    assert fake.auth_headers == [("/api/model-runners/claim", f"Bearer {TOKEN}")]


def test_main_accepts_token_from_environment(fake: FakeLodge, tmp_path: Path) -> None:
    code = main(_argv(tmp_path), environ={"LODGE_RUNNER_TOKEN": TOKEN}, transport=fake.transport())
    assert code == 0
    assert len(fake.claim_bodies) == 1


def test_main_exits_nonzero_on_401(tmp_path: Path) -> None:
    transport = httpx.MockTransport(lambda request: httpx.Response(401, json={"detail": "revoked"}))
    code = main(_argv(tmp_path), environ={"LODGE_RUNNER_TOKEN": TOKEN}, transport=transport)
    assert code == 3


@pytest.mark.parametrize("mode", [0o640, 0o604, 0o660, 0o644])
def test_group_or_world_readable_token_file_is_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], mode: int
) -> None:
    token = _token_file(tmp_path, mode)
    assert main(_argv(tmp_path, "--token-file", str(token)), environ={}) == 2
    err = capsys.readouterr().err
    assert "refusing to start" in err
    assert "chmod 600" in err
    assert TOKEN not in err


@pytest.mark.parametrize(
    "extra",
    [
        ["--token", TOKEN],
        [f"--token={TOKEN}"],
        ["--tok", TOKEN],
        ["--bogus", TOKEN],
    ],
)
def test_token_never_accepted_or_echoed_from_argv(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
    extra: list[str],
) -> None:
    caplog.set_level(logging.DEBUG)
    assert main(_argv(tmp_path, *extra), environ={"LODGE_RUNNER_TOKEN": TOKEN}) == 2
    captured = capsys.readouterr()
    assert TOKEN not in captured.err
    assert TOKEN not in captured.out
    assert TOKEN not in caplog.text


def test_invalid_token_value_is_not_echoed(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    secret = "lmr_not-a-real-token-secret"
    token = _token_file(tmp_path, content=secret)
    assert main(_argv(tmp_path, "--token-file", str(token)), environ={}) == 2
    err = capsys.readouterr().err
    assert "not a valid lmr_ token" in err
    assert secret not in err


def test_token_file_and_environment_together_are_refused(
    tmp_path: Path, capsys: pytest.CaptureFixture
) -> None:
    token = _token_file(tmp_path)
    code = main(_argv(tmp_path, "--token-file", str(token)), environ={"LODGE_RUNNER_TOKEN": TOKEN})
    assert code == 2
    assert "not both" in capsys.readouterr().err


def test_missing_token_is_refused(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    assert main(_argv(tmp_path), environ={}) == 2
    assert "a runner token is required" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (["--label", "extra"], "no --env given for label(s): extra"),
        (["--label", "GPU", "--env", f"GPU={sys.executable}"], "lowercase"),
        (["--env", "other=/usr/bin/true"], "--env given for label(s) without --label: other"),
        (["--env", f"{LABEL}={sys.executable}"], "--env given more than once"),
        (["--label", LABEL], "each --label may be given only once"),
    ],
)
def test_label_env_pairing(
    tmp_path: Path, capsys: pytest.CaptureFixture, argv: list[str], message: str
) -> None:
    code = main(_argv(tmp_path, *argv), environ={"LODGE_RUNNER_TOKEN": TOKEN})
    assert code == 2
    assert message in capsys.readouterr().err


def test_python_executable_must_exist_and_be_executable(
    tmp_path: Path, capsys: pytest.CaptureFixture
) -> None:
    not_exec = tmp_path / "python"
    not_exec.write_text("")
    not_exec.chmod(0o644)
    base = ["--url", BASE_URL, "--label", LABEL, "--workdir", str(tmp_path / "w")]
    environ = {"LODGE_RUNNER_TOKEN": TOKEN}
    assert main([*base, "--env", f"{LABEL}=/nonexistent/python"], environ=environ) == 2
    assert "does not exist" in capsys.readouterr().err
    assert main([*base, "--env", f"{LABEL}={not_exec}"], environ=environ) == 2
    assert "is not executable" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("url", "message"),
    [
        ("http://lodge.example.com", "must use https"),
        ("https://user:pw@lodge.example.com", "credentials"),
        ("https://lodge.example.com/app", "without a path"),
        ("lodge.example.com", "absolute http(s) URL"),
    ],
)
def test_url_validation(tmp_path: Path, capsys: pytest.CaptureFixture, url: str, message: str):
    argv = _argv(tmp_path)
    argv[1] = url
    assert main(argv, environ={"LODGE_RUNNER_TOKEN": TOKEN}) == 2
    assert message in capsys.readouterr().err


def test_secrets_never_in_reprs() -> None:
    lease = Lease(run_id="r", lease_token="secretlease", heartbeat_interval_seconds=1)
    assert "secretlease" not in repr(lease)
    assert TOKEN not in repr(make_config(Path("/tmp/x")))


def test_logs_redact_capability_urls_and_tokens(capsys: pytest.CaptureFixture) -> None:
    configure_logging()
    logger = get_logger("lodge_runner_host.test")
    logger.info("fetch %s and %s with %s", "/api/media/m1abc", "/api/objects/v2xyz?x=1", TOKEN)
    logger.info("multi\nline")
    out = capsys.readouterr().out
    assert "m1abc" not in out and "v2xyz" not in out and TOKEN not in out
    assert "/api/media/<redacted>" in out
    assert "/api/objects/<redacted>?x=1" in out
    assert "multi\\nline" in out
    assert out.count("\n") == 2
    assert redact("https://h/api/media/tok123 end") == "https://h/api/media/<redacted> end"


def test_child_environment_is_minimal_and_tokenless() -> None:
    env = child_environment(
        {
            "PATH": "/usr/bin",
            "LODGE_RUNNER_TOKEN": TOKEN,
            "CUDA_VISIBLE_DEVICES": "0",
            "AWS_SECRET_ACCESS_KEY": "nope",
            "LC_ALL": "C",
        }
    )
    assert env == {
        "PATH": "/usr/bin",
        "CUDA_VISIBLE_DEVICES": "0",
        "LC_ALL": "C",
        "PYTHONUNBUFFERED": "1",
    }


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ('{"phase": "inference", "percent": 42.5, "message": "ok"}',
         {"phase": "inference", "percent": 42.5, "message": "ok"}),
        ('{"phase": "Bad Phase", "percent": -5}', {"percent": 0.0}),
        ('{"percent": 1000}', {"percent": 100.0}),
        ('{"percent": true}', None),
        ('{"percent": NaN}', None),
        ('{"message": "' + "x" * 2500 + '"}', {"message": "x" * 2000}),
        ('{"phase": "' + "a" * 65 + '"}', None),
        ("not json", None),
        ("[1, 2]", None),
        ("{broken", None),
    ],
)  # fmt: skip
def test_progress_line_parsing(line: str, expected: dict | None) -> None:
    assert parse_progress_line(line) == expected
