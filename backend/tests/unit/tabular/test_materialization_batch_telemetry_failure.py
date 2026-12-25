"""Phase telemetry failures stay isolated from materialization writes."""

from types import SimpleNamespace
from unittest.mock import MagicMock

from backend.modules.ontology.tabular_mapping.materialization.batching import (
    MaterializedRowBatchWriter,
)
from backend.modules.ontology.tabular_mapping.materialization.progress import StageTimings


def test_failed_stage_timing_update_is_contained_by_telemetry_boundary(caplog) -> None:
    session = MagicMock()
    session.begin_nested.side_effect = RuntimeError("telemetry database unavailable")
    writer = object.__new__(MaterializedRowBatchWriter)
    writer.session = session
    writer.run = SimpleNamespace(id="run-id", lease_token="lease-token")
    writer.stage_timings_sec = StageTimings()

    with caplog.at_level("WARNING"):
        writer._persist_stage_timings()

    session.begin_nested.assert_called_once_with()
    # The failure is best effort; the caller can continue to drain and commit
    # its row writes using the same checked-out session.
    assert session.rollback.call_count == 0
    assert "stage timing write failed" in caplog.text
