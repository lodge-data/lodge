"""Bounded streaming behavior for property-index stage telemetry."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from backend.core.observability.property_index_stage_collector import (
    PropertyIndexStageCollector,
)

pytestmark = pytest.mark.unit


def test_collector_drops_partial_stream_on_cursor_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    row = {
        "child_run": "child-id",
        "parent_run": "parent-id",
        "mapping": "mapping-id",
        "mapping_name": "players",
        "status": "running",
        "current_stage": "index_typed_property_values",
        "rows_processed": 1,
        "rows_total": 2,
        "work_units_done": 1,
        "work_units_total": 2,
        "dispatch_count": 1,
        "attempt_count": 1,
        **dict.fromkeys(
            (
                "created_at",
                "first_claimed_at",
                "heartbeat_at",
                "progress_at",
                "active_stage_started_at",
                "active_stage_heartbeat_at",
                "cancel_requested_at",
                "completed_at",
            )
        ),
        "telemetry": {},
    }

    class FailingRows:
        def __iter__(self):
            yield row
            raise RuntimeError("cursor disconnected")

    connection = MagicMock()
    connection.execution_options.return_value = connection
    connection.execute.return_value.mappings.return_value.yield_per.return_value = FailingRows()
    context = MagicMock()
    context.__enter__.return_value = connection
    monkeypatch.setattr("backend.app_database.engine", SimpleNamespace(connect=lambda: context))

    families = list(PropertyIndexStageCollector().collect())

    assert all(not family.samples for family in families)
