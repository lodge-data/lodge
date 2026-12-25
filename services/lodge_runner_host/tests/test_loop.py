"""The claim loop: idle backoff, retries, 401 exit, completion handling, startup cleanup."""

from __future__ import annotations

import logging
import threading
import time
from pathlib import Path

import httpx
import pytest

from lodge_runner_host.runner import EXIT_UNAUTHORIZED, IdleBackoff
from lodge_runner_host.tests.fakes import (
    BUNDLE_URL,
    TABLE_URL,
    TOKEN,
    VIDEO_URL,
    Blob,
    FakeLodge,
    bundle_files,
    make_claim,
    make_tar_gz,
    run_host,
)


def test_idle_backoff_doubles_to_cap_and_resets() -> None:
    backoff = IdleBackoff(2.0, 30.0)
    assert [backoff.next_delay() for _ in range(6)] == [2, 4, 8, 16, 30, 30]
    backoff.reset()
    assert backoff.next_delay() == 2


def _record_claim_times(fake: FakeLodge) -> list[float]:
    times: list[float] = []
    original = fake.handle

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/model-runners/claim":
            times.append(time.monotonic())
        return original(request)

    fake.handle = handle  # type: ignore[method-assign]
    return times


def _stop_after(seconds: float) -> threading.Event:
    shutdown = threading.Event()
    threading.Timer(seconds, shutdown.set).start()
    return shutdown


def test_idle_claims_back_off_exponentially(fake: FakeLodge, tmp_path: Path) -> None:
    times = _record_claim_times(fake)
    shutdown = _stop_after(0.6)

    code = run_host(
        fake,
        tmp_path / "work",
        shutdown=shutdown,
        once=False,
        idle_initial_seconds=0.02,
        idle_max_seconds=0.16,
    )

    assert code == 0
    gaps = [later - earlier for earlier, later in zip(times, times[1:], strict=False)]
    assert len(gaps) >= 4
    assert gaps[0] < gaps[2]
    assert gaps[2] >= 0.07
    assert max(gaps) < 0.4
    assert fake.completes == []


def test_claim_retries_5xx_and_429(fake: FakeLodge, tmp_path: Path) -> None:
    fake.claim_responses += [
        httpx.Response(503),
        httpx.Response(429, headers={"Retry-After": "0"}),
        httpx.Response(500),
    ]

    assert run_host(fake, tmp_path / "work") == 0
    assert len(fake.claim_bodies) == 4


def test_lodge_down_between_runs_never_gives_up(fake: FakeLodge, tmp_path: Path) -> None:
    fake.claim_responses += [httpx.Response(502)] * 9
    shutdown = _stop_after(0.8)

    assert run_host(fake, tmp_path / "work", shutdown=shutdown, once=False) == 0
    # Two exhausted bounded retry rounds (4 attempts each), then recovery to 204s.
    assert len(fake.claim_bodies) > 9


def test_claim_401_exits_nonzero(
    fake: FakeLodge, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    fake.claim_responses.append(httpx.Response(401, json={"detail": "runner token revoked"}))

    assert run_host(fake, tmp_path / "work", once=False) == EXIT_UNAUTHORIZED
    assert "rejected the runner token" in caplog.text
    assert "runner token revoked" in caplog.text
    assert TOKEN not in caplog.text


def _failing_claim(fake: FakeLodge) -> dict:
    bundle = make_tar_gz(bundle_files())
    fake.blobs[BUNDLE_URL] = Blob(bundle)
    fake.blobs[VIDEO_URL] = Blob(b"v")
    fake.blobs[TABLE_URL] = Blob(b"t")
    claim = make_claim(bundle=bundle, video=b"v", table=b"t", bundle_sha="1" * 64)
    fake.claim_responses.append(claim)
    return claim


def test_complete_retries_5xx(fake: FakeLodge, tmp_path: Path) -> None:
    _failing_claim(fake)
    fake.complete_responses += [httpx.Response(503), httpx.Response(502)]

    assert run_host(fake, tmp_path / "work") == 0
    assert len(fake.completes) == 3
    assert all(body == fake.completes[0] for body in fake.completes)


def test_complete_409_is_logged(
    fake: FakeLodge, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    _failing_claim(fake)
    fake.complete_responses.append(
        httpx.Response(409, json={"detail": {"code": "run_finished", "message": "done"}})
    )

    assert run_host(fake, tmp_path / "work") == 0
    assert len(fake.completes) == 1
    assert "completion refused" in caplog.text


def test_complete_422_on_success_reports_failure(fake: FakeLodge, tmp_path: Path) -> None:
    bundle = make_tar_gz(bundle_files())
    fake.blobs[BUNDLE_URL] = Blob(bundle)
    fake.blobs[VIDEO_URL] = Blob(b"v")
    fake.blobs[TABLE_URL] = Blob(b"t")
    fake.claim_responses.append(
        make_claim(bundle=bundle, video=b"v", table=b"t", params={"linger": 0})
    )
    fake.complete_responses.append(
        httpx.Response(422, json={"detail": {"code": "invalid_manifest", "message": "bad cols"}})
    )

    assert run_host(fake, tmp_path / "work") == 0
    assert [body["status"] for body in fake.completes] == ["succeeded", "failed"]
    assert fake.completes[1]["error_message"] == "Lodge rejected the result manifest: bad cols"


def test_stale_run_dirs_are_removed_at_startup(fake: FakeLodge, tmp_path: Path) -> None:
    stale = tmp_path / "work" / "runs" / "old-run"
    locked = stale / "bundle" / "locked"
    locked.mkdir(parents=True)
    (locked / "file").write_text("x")
    locked.chmod(0o500)

    assert run_host(fake, tmp_path / "work") == 0
    assert list((tmp_path / "work" / "runs").iterdir()) == []


def test_unconfigured_label_fails_the_run(fake: FakeLodge, tmp_path: Path) -> None:
    claim = _failing_claim(fake)
    claim["manifest"]["runner_label"] = "cpu-only"

    assert run_host(fake, tmp_path / "work") == 0
    message = fake.completes[0]["error_message"]
    assert message == "runner label 'cpu-only' is not configured on this host"


def test_invalid_manifest_fails_the_run(fake: FakeLodge, tmp_path: Path) -> None:
    claim = _failing_claim(fake)
    del claim["manifest"]["inputs"]

    assert run_host(fake, tmp_path / "work") == 0
    assert fake.completes[0]["error_message"] == "invalid run manifest: inputs must be a list"


def test_unusable_claim_is_skipped(
    fake: FakeLodge, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    fake.claim_responses.append({"run_id": "../../etc", "lease_token": "x"})

    assert run_host(fake, tmp_path / "work") == 0
    assert fake.completes == []
    assert "invalid run_id" in caplog.text
