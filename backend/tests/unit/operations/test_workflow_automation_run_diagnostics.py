"""Run-node diagnostics reach the caller.

A connector parked in transient-retry backoff previously reported RUNNING with
an opaque phase string and nothing else: the underlying error was written to
``IngestionJob.result_details`` and read by no one. Callers could not tell
backoff from a hang, so they cancelled runs that were retrying normally. These
tests pin the fields that make that distinction possible.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any

from backend.core.agent.workflow_automation.tool_control_run_mixin import (
    MAX_WAIT_FOR_RUN_SECONDS,
    _annotate_wait_timeout,
)
from backend.core.agent.workflow_automation.tool_query_support import serialize_run_node
from backend.models.connectors.ingestion_jobs import IngestionJob
from backend.models.pipelines.enums import ManagedPipelineRunStatus
from backend.modules.managed_pipelines.runtime.connector_assets import job_diagnostics


def _node(**overrides: Any) -> SimpleNamespace:
    base: dict[str, Any] = {
        "node_key": "ingest_2024",
        "status": ManagedPipelineRunStatus.RUNNING.value,
        "counts": {},
        "output_assets": [],
        "error_samples": [],
        "skipped_reason": None,
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def test_retry_state_surfaces_the_underlying_error_and_attempt_budget() -> None:
    node = _node(
        counts={
            "phase": "retrying_transient_failure",
            "transient_retry_attempts": 2,
            "transient_retry_max_attempts": 5,
            "transient_retry_delay_seconds": 120.0,
            "last_transient_error": "Connector sync failed: network -- HTTP 403",
            "error_kind": "network",
        }
    )

    serialized = serialize_run_node(node)

    retry = serialized["retry"]
    assert retry["attempt"] == 2
    assert retry["max_attempts"] == 5
    assert retry["delay_seconds"] == 120.0
    assert retry["last_error"] == "Connector sync failed: network -- HTTP 403"
    assert retry["error_kind"] == "network"
    # The guidance exists so a caller does not read backoff as a stall.
    assert "not a hang" in retry["guidance"]
    assert "120s" in retry["guidance"]


def test_node_without_retry_state_omits_the_retry_block() -> None:
    serialized = serialize_run_node(_node(counts={"phase": "processing_source_files"}))

    assert "retry" not in serialized
    assert "errors" not in serialized


def test_failed_node_surfaces_its_error_samples() -> None:
    node = _node(
        status=ManagedPipelineRunStatus.FAILED.value,
        error_samples=[
            {
                "message": "connector ingestion job failed",
                "kind": "permission_drift",
                "where": "connector_sync",
                "traceback": "Traceback (most recent call last): ...",
            }
        ],
    )

    serialized = serialize_run_node(node)

    assert serialized["errors"] == [
        {
            "message": "connector ingestion job failed",
            "kind": "permission_drift",
            "where": "connector_sync",
            "traceback": "Traceback (most recent call last): ...",
        }
    ]
    # Stored tracebacks are already redacted at construction. Keeping them in
    # the agent response prevents an opaque "see server logs" dead end.


def test_skipped_node_reports_why_it_was_skipped() -> None:
    node = _node(
        status=ManagedPipelineRunStatus.SKIPPED.value,
        skipped_reason="operator cancelled the pipeline run",
    )

    assert serialize_run_node(node)["skipped_reason"] == "operator cancelled the pipeline run"


def test_job_diagnostics_extracts_the_retry_explanation() -> None:
    job = IngestionJob(
        connector_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        status="running",
        result_details={
            "phase": "retrying_transient_failure",
            "phase_label": "Retrying connector after transient failure",
            "transient_retry_attempts": 3,
            "transient_retry_max_attempts": 5,
            "transient_retry_delay_seconds": 240.0,
            "last_transient_error": "Connector sync failed: unknown -- login required",
            "error_kind": "unknown",
            "error_terminal": False,
            # Bulk progress payload that must not leak onto the node.
            "processed_document_ids": [str(uuid.uuid4())],
            "active_extractions": [],
        },
    )

    diagnostics = job_diagnostics(job)

    assert diagnostics["transient_retry_attempts"] == 3
    assert diagnostics["last_transient_error"] == (
        "Connector sync failed: unknown -- login required"
    )
    assert diagnostics["error_terminal"] is False
    assert "processed_document_ids" not in diagnostics
    assert "active_extractions" not in diagnostics


def test_job_diagnostics_keeps_an_unknown_total_on_the_node() -> None:
    job = IngestionJob(
        connector_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        status="running",
        result_details={"phase": "processing_source_files", "total_known": False},
    )

    assert job_diagnostics(job)["total_known"] is False


def test_job_diagnostics_tolerates_missing_result_details() -> None:
    job = IngestionJob(
        connector_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        status="pending",
        result_details=None,
    )

    assert job_diagnostics(job) == {}


def test_reconcile_carries_retry_diagnostics_onto_the_run_node() -> None:
    """The reconcile pass replaces ``counts`` wholesale, so it must re-supply
    the diagnostics or every poll erases the retry explanation again."""
    from backend.modules.managed_pipelines.runtime.connector_lifecycle import (
        reconcile_connector_node,
    )

    job_id = uuid.uuid4()
    project_id = uuid.uuid4()
    connector_id = uuid.uuid4()
    job = IngestionJob(
        id=job_id,
        connector_id=connector_id,
        project_id=project_id,
        tenant_id=None,
        status="running",
        total_files=353,
        processed_files=0,
        skipped_files=0,
        failed_files=0,
        result_details={
            "phase": "retrying_transient_failure",
            "phase_label": "Retrying connector after transient failure",
            "transient_retry_attempts": 1,
            "transient_retry_max_attempts": 5,
            "transient_retry_delay_seconds": 30.0,
            "last_transient_error": "Connector sync failed: network -- timeout",
        },
    )
    run_node = SimpleNamespace(
        node_key="ingest_2024",
        status=ManagedPipelineRunStatus.RUNNING.value,
        project_id=project_id,
        tenant_id=None,
        counts={},
        output_assets=[
            {
                "asset_kind": "ingestion_job",
                "asset_id": str(job_id),
                "connector_id": str(connector_id),
            }
        ],
    )

    class _Session:
        def get(self, _model: Any, _pk: Any) -> IngestionJob:
            return job

        def add(self, _obj: Any) -> None:
            return None

    finished = reconcile_connector_node(
        _Session(),  # type: ignore[arg-type]
        run_node,  # type: ignore[arg-type]
        datetime.now(timezone.utc),
        max_attempts=5,
    )

    assert finished is False
    assert run_node.counts["phase"] == "retrying_transient_failure"
    assert run_node.counts["transient_retry_attempts"] == 1
    assert run_node.counts["last_transient_error"] == "Connector sync failed: network -- timeout"
    assert run_node.counts["total_files"] == 353


def test_wait_timeout_over_a_retrying_connector_says_keep_waiting() -> None:
    result = _annotate_wait_timeout(
        {
            "run": {
                "status": ManagedPipelineRunStatus.RUNNING.value,
                "nodes": [
                    {
                        "node_key": "ingest_2024",
                        "status": ManagedPipelineRunStatus.RUNNING.value,
                        "retry": {
                            "attempt": 2,
                            "max_attempts": 5,
                            "last_error": "HTTP 403",
                        },
                    }
                ],
            }
        },
        30,
    )

    next_step = result["next_step"]
    assert "retrying, not hung" in next_step
    assert "attempt 2 of 5" in next_step
    assert "HTTP 403" in next_step


def test_wait_timeout_without_retry_state_still_says_it_is_not_a_failure() -> None:
    result = _annotate_wait_timeout(
        {"run": {"status": ManagedPipelineRunStatus.RUNNING.value, "nodes": []}},
        30,
    )

    assert "not a failure" in result["next_step"]


def test_source_progress_reporter_carries_provider_wait_details(monkeypatch) -> None:
    import backend.workers.connectors.progress as connector_progress

    updates: list[dict[str, Any]] = []
    monkeypatch.setattr(
        connector_progress,
        "update_pipeline_connector_progress",
        lambda **kwargs: updates.append(kwargs),
    )
    reporter = connector_progress.pipeline_source_progress_reporter(
        job_id=uuid.uuid4(),
        dispatch_context={"source": "managed_pipeline"},
        session_factory=lambda: None,
    )
    reporter(
        {
            "phase": "provider_rate_limited",
            "phase_label": "Waiting on provider rate limit",
            "message": "CollegeBasketballData.com returned HTTP 429 for /games/players",
            "counts": {"provider_status_code": 429},
            "recent_errors": ["HTTP 429"],
        }
    )

    assert updates[0]["phase"] == "provider_rate_limited"
    assert updates[0]["counts"] == {
        "provider_status_code": 429,
        "status_message": "CollegeBasketballData.com returned HTTP 429 for /games/players",
    }
    assert updates[0]["recent_errors"] == ["HTTP 429"]


def test_wait_ceiling_spans_a_full_connector_backoff() -> None:
    """A ceiling below the connector retry delay guarantees every wait over a
    retrying connector expires mid-backoff."""
    from backend.workers.connectors.retry import (
        CONNECTOR_TRANSIENT_JOB_RETRY_MAX_DELAY_SECONDS,
    )

    assert MAX_WAIT_FOR_RUN_SECONDS >= CONNECTOR_TRANSIENT_JOB_RETRY_MAX_DELAY_SECONDS
