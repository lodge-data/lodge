"""A sync's warnings reach the connection, and a clean sync clears them."""

import time
import uuid
from contextlib import contextmanager
from types import SimpleNamespace

from backend.core.connectors.runtime.sync_result import SyncResult
from backend.workers.connectors import sync_completion

WARNING = {"code": "asana_reconnect_for_teams", "message": "Reconnect Asana."}


def _complete(monkeypatch, connector, result_details, prior_result_details):
    @contextmanager
    def get_session():
        yield SimpleNamespace(add=lambda _row: None, commit=lambda: None)

    monkeypatch.setattr(sync_completion, "writable_connector", lambda _s, _id: connector)
    monkeypatch.setattr(sync_completion, "release_finished_job_events", lambda _s, _id: None)
    jobs = []
    sync_completion.complete_connector_sync(
        job_id=uuid.uuid4(),
        connector_id=uuid.uuid4(),
        connector_type="asana",
        started_at=time.perf_counter(),
        sync_result=SyncResult(),
        result_details=result_details,
        prior_result_details=prior_result_details,
        cumulative_processed_document_ids=set(),
        prior_document_count=0,
        prior_processed_files=0,
        prior_skipped_files=0,
        prior_failed_files=0,
        prior_total_files=0,
        transient_failure_escalation_threshold=3,
        get_session=get_session,
        update_job=lambda _id, **fields: jobs.append(fields),
        release_dispatch_lock_now=lambda: None,
        advance_pipeline_for_connector_job=lambda **_kw: None,
        connector_error_from_sync_result=lambda _result: None,
    )
    return jobs[-1]


def test_sync_warnings_reach_the_connection_and_a_clean_sync_clears_them(monkeypatch):
    connector = SimpleNamespace(
        last_sync_summary=None,
        status="active",
        consecutive_failures=0,
        last_error_at=None,
        last_error_kind=None,
        retry_not_before=None,
    )

    _complete(monkeypatch, connector, {"asana": {"tables": []}, "warnings": [WARNING]}, {})
    assert connector.last_sync_summary["warnings"] == [WARNING]

    # The next sync's job starts from its own dispatch details, not the last
    # summary, and the connection's summary is replaced rather than merged.
    job = _complete(
        monkeypatch,
        connector,
        {"asana": {"tables": []}},
        {"dispatch_context": {"source": "manual"}},
    )
    assert "warnings" not in connector.last_sync_summary
    assert "warnings" not in job["result_details"]
