"""Per-step metrics the model prints reach Lodge without ever endangering the run."""

from __future__ import annotations

import logging
from pathlib import Path

import httpx
import pytest

from lodge_runner_host.execution import parse_progress_line
from lodge_runner_host.tests.fakes import (
    BUNDLE_URL,
    TABLE_URL,
    VIDEO_URL,
    Blob,
    FakeLodge,
    bundle_files,
    make_claim,
    make_tar_gz,
    run_host,
)

VIDEO = bytes(range(256)) * 40
TABLE = b"PAR1-context-table-bytes"


def _claim(fake: FakeLodge, tmp_path: Path) -> dict:
    bundle = make_tar_gz(bundle_files())
    fake.blobs[BUNDLE_URL] = Blob(bundle)
    fake.blobs[VIDEO_URL] = Blob(VIDEO)
    fake.blobs[TABLE_URL] = Blob(TABLE)
    claim = make_claim(
        bundle=bundle,
        video=VIDEO,
        table=TABLE,
        params={"mode": "metrics", "probe": str(tmp_path / "probe.json")},
    )
    fake.claim_responses.append(claim)
    return claim


def _points(fake: FakeLodge) -> list[tuple[str, int, float]]:
    return [
        (point["name"], point["step"], point["value"])
        for batch in fake.metric_batches
        for point in batch["points"]
    ]


def test_metric_lines_are_delivered_before_the_run_completes(
    fake: FakeLodge, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    claim = _claim(fake, tmp_path)

    assert run_host(fake, tmp_path / "work") == 0

    assert sorted(_points(fake)) == sorted(
        [
            ("loss", 0, 1.0),
            ("accuracy", 0, 0.5),
            ("loss", 1, 0.5),
            ("accuracy", 1, 0.5),
            ("loss", 2, 1.0 / 3),
            ("accuracy", 2, 0.5),
            ("loss", 3, 0.1),
        ]
    )
    assert all(batch["lease_token"] == claim["lease_token"] for batch in fake.metric_batches)
    assert fake.completes[0]["status"] == "succeeded"
    assert "invalid metric name 'bad name'" in caplog.text
    assert "metric 'nan' is not a finite number" in caplog.text
    assert "metrics need a whole-number step" in caplog.text


def test_metrics_lodge_refuses_are_logged_and_never_fail_the_run(
    fake: FakeLodge, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    _claim(fake, tmp_path)
    fake.metrics_responses.append(
        httpx.Response(422, json={"detail": {"code": "metric_limit", "message": "too many"}})
    )

    assert run_host(fake, tmp_path / "work") == 0

    assert fake.completes[0]["status"] == "succeeded"
    assert "points and they are dropped" in caplog.text


def test_undelivered_metrics_are_retried_on_the_next_flush(fake: FakeLodge, tmp_path: Path) -> None:
    _claim(fake, tmp_path)
    fake.metrics_responses.extend([httpx.Response(503)] * 8)

    assert run_host(fake, tmp_path / "work") == 0

    assert fake.completes[0]["status"] == "succeeded"
    assert len(_points(fake)) >= 7  # every attempt carried the pending points


@pytest.mark.parametrize(
    ("line", "points", "refused"),
    [
        ('{"step": 4, "metrics": {"loss": 0.5}}', 1, 0),
        ('{"step": 4, "metrics": {"loss": true}}', 0, 1),
        ('{"step": -1, "metrics": {"loss": 0.5}}', 0, 1),
        ('{"step": 1.5, "metrics": {"loss": 0.5}}', 0, 1),
        ('{"metrics": {"loss": 0.5}}', 0, 1),
        ('{"step": 2, "metrics": [1, 2]}', 0, 1),
        ('{"step": 2, "metrics": {"loss": Infinity}}', 0, 1),
        ('{"percent": 10}', 0, 0),
    ],
)
def test_metric_lines_are_validated(line: str, points: int, refused: int) -> None:
    update = parse_progress_line(line) or {}
    assert len(update.get("metrics", [])) == points
    assert len(update.get("metrics_refused", [])) == refused
