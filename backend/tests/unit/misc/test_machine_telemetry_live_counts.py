"""A live source's window counts reach the run node and survive the next window's start."""

from __future__ import annotations

import uuid

import pytest

from backend.models.connectors.ingestion_jobs import IngestionJob
from backend.modules.managed_pipelines.runtime.connector_assets import (
    carry_live_counts,
    job_counts,
)

pytestmark = pytest.mark.unit

HEALTH = {"status": "healthy", "messages_accepted": 120}
WINDOW = {"messages_read": 12, "rows_appended": 9}


def _job(details: dict | None) -> IngestionJob:
    return IngestionJob(
        id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        job_type="connector_sync",
        status="complete",
        result_details=details,
    )


def test_a_finished_window_puts_its_counts_and_health_on_the_node() -> None:
    counts = job_counts(
        _job({"machine_telemetry": {"tables": [], "window": WINDOW, "health": HEALTH}})
    )

    assert counts["live_window"] == WINDOW and counts["live_health"] == HEALTH


def test_an_ordinary_sync_reports_no_live_counts() -> None:
    assert "live_window" not in job_counts(_job({"postgres": {"tables": []}}))


def test_a_running_window_keeps_the_previous_windows_counts_until_it_reports() -> None:
    previous = {"live_window": WINDOW, "live_health": HEALTH, "processed_files": 1}
    running = carry_live_counts(previous, {"processed_files": 0, "phase": "running"})

    assert running["live_window"] == WINDOW and running["live_health"] == HEALTH
    fresh = {"live_window": {"messages_read": 3, "rows_appended": 3}}
    assert carry_live_counts(previous, dict(fresh))["live_window"] == fresh["live_window"]
