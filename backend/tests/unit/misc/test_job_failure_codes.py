"""Async job failures carry the ai_not_configured code next to their message.

A customer-only workspace without its own AI keys refuses AI work with
``AINotConfiguredError``. Pipeline steps, agent tasks, connector syncs and
ingestion jobs fail after their request returned, so the code must be stored
on the failure record and exposed by the read models.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any

import pytest

import backend.workers.connectors.sync_failure as sync_failure
import backend.workers.runtime as worker_runtime
from backend.core.jobs.failure_codes import failure_code, known_failure_code
from backend.models.connectors.ingestion_jobs import IngestionJobRead
from backend.models.pipelines.runs import ManagedPipelineRunNode
from backend.models.pipelines.schemas import ManagedPipelineRunNodeRead, ManagedPipelineRunRead
from backend.modules.managed_pipelines.agent_task_runtime_gates import _gate_loop_failure
from backend.modules.managed_pipelines.runs import state as run_state
from backend.modules.managed_pipelines.service import ManagedPipelineConflictError
from backend.modules.metering.customer_ai import AINotConfiguredError
from backend.workers.connectors.sync_failure import handle_connector_sync_failure
from backend.workers.documents.upload_processing import run_document_upload

AI_CODE = {"error_code": "ai_not_configured"}
NO_CODE = {"error_code": None}
NOW = datetime(2026, 11, 8, tzinfo=timezone.utc)


def _refusal() -> AINotConfiguredError:
    return AINotConfiguredError("AI model", "Connect your own AI model in AI settings.")


def _wrapped_refusal() -> ManagedPipelineConflictError:
    try:
        try:
            raise _refusal()
        except AINotConfiguredError as exc:
            raise ManagedPipelineConflictError(str(exc)) from exc
    except ManagedPipelineConflictError as wrapped:
        return wrapped


def _run_node(**overrides: Any) -> ManagedPipelineRunNode:
    values: dict[str, Any] = {
        "id": uuid.uuid4(),
        "run_id": uuid.uuid4(),
        "definition_id": uuid.uuid4(),
        "project_id": uuid.uuid4(),
        "node_key": "agent",
        "node_type": "agent_run",
        "status": "running",
        "attempt_count": 1,
        "created_at": NOW,
        "updated_at": NOW,
    }
    values.update(overrides)
    return ManagedPipelineRunNode(**values)


# --- the shared helper ---------------------------------------------------


def test_failure_code_names_ai_not_configured() -> None:
    assert failure_code(_refusal()) == "ai_not_configured"


def test_failure_code_follows_explicit_cause() -> None:
    assert failure_code(_wrapped_refusal()) == "ai_not_configured"


def test_failure_code_reads_a_wrapper_error_code() -> None:
    assert failure_code(ManagedPipelineConflictError("x", error_code="ai_not_configured")) == (
        "ai_not_configured"
    )
    assert failure_code(ManagedPipelineConflictError("x", error_code="made_up")) is None


@pytest.mark.parametrize(
    "exc",
    [RuntimeError("provider timed out"), ValueError("bad row"), None],
)
def test_failure_code_is_none_for_other_errors(exc: BaseException | None) -> None:
    assert failure_code(exc) is None


def test_failure_code_ignores_implicit_context() -> None:
    """An error raised while handling a refusal is a different failure."""
    try:
        try:
            raise _refusal()
        except AINotConfiguredError:
            raise RuntimeError("cleanup failed")  # noqa: B904 - the implicit context is the case
    except RuntimeError as exc:
        assert failure_code(exc) is None


def test_known_failure_code_rejects_unknown_values() -> None:
    assert known_failure_code("ai_not_configured") == "ai_not_configured"
    assert known_failure_code("made_up") is None
    assert known_failure_code(None) is None
    assert known_failure_code(["ai_not_configured"]) is None


# --- pipeline steps and agent tasks --------------------------------------


def test_failed_step_records_code_without_traceback() -> None:
    node = _run_node()

    run_state.mark_node_failed(
        node,
        now=NOW,
        message="refused",
        exc=_wrapped_refusal(),
        kind="Conflict",
        include_traceback=False,
    )

    sample = node.error_samples[0]
    assert sample["error_code"] == "ai_not_configured"
    assert "traceback" not in sample


def test_failed_step_records_code_from_exc() -> None:
    node = _run_node()

    run_state.mark_node_failed(node, now=NOW, message="refused", exc=_refusal())

    assert node.error_samples[0]["error_code"] == "ai_not_configured"


def test_failed_step_has_no_code_for_other_errors() -> None:
    node = _run_node()

    run_state.mark_node_failed(node, now=NOW, message="boom", exc=RuntimeError("boom"))

    assert "error_code" not in node.error_samples[0]


def test_retried_step_records_code_on_its_attempt_sample() -> None:
    node = _run_node()

    run_state.reset_node_for_retry(node, message="refused", exc=_refusal())
    run_state.reset_node_for_retry(node, message="boom", exc=RuntimeError("boom"))

    assert node.error_samples[0]["error_code"] == "ai_not_configured"
    assert "error_code" not in node.error_samples[1]


def test_agent_loop_refusal_keeps_its_code_through_the_gate() -> None:
    context = SimpleNamespace(
        result={
            "final_text": "",
            "events": [
                {
                    "type": "error",
                    "message": "Connect your own AI model in AI settings.",
                    "code": "ai_not_configured",
                }
            ],
        }
    )

    with pytest.raises(ManagedPipelineConflictError) as raised:
        _gate_loop_failure(context)  # type: ignore[arg-type]

    assert str(raised.value) == "Connect your own AI model in AI settings."
    assert failure_code(raised.value) == "ai_not_configured"


def test_agent_loop_other_error_has_no_code() -> None:
    context = SimpleNamespace(
        result={"final_text": "", "events": [{"type": "error", "message": "quota exceeded"}]}
    )

    with pytest.raises(ManagedPipelineConflictError) as raised:
        _gate_loop_failure(context)  # type: ignore[arg-type]

    assert failure_code(raised.value) is None


def _node_read(node: ManagedPipelineRunNode) -> ManagedPipelineRunNodeRead:
    return ManagedPipelineRunNodeRead.model_validate(node)


def test_step_read_exposes_code_and_keeps_it_when_samples_are_withheld() -> None:
    node = _run_node()
    run_state.mark_node_failed(node, now=NOW, message="refused", exc=_refusal())

    read = _node_read(node)
    withheld = read.model_copy(update={"error_samples": []})

    assert read.error_code == "ai_not_configured"
    assert withheld.error_code == "ai_not_configured"


def test_step_read_has_no_code_for_other_errors_or_after_success() -> None:
    failed = _run_node()
    run_state.mark_node_failed(failed, now=NOW, message="boom", exc=RuntimeError("boom"))
    recovered = _run_node()
    run_state.reset_node_for_retry(recovered, message="refused", exc=_refusal())
    run_state.mark_node_succeeded(recovered, now=NOW)

    assert _node_read(failed).error_code is None
    assert _node_read(recovered).error_code is None


def _run_read(status: str, nodes: list[ManagedPipelineRunNodeRead]) -> ManagedPipelineRunRead:
    run = ManagedPipelineRunRead.model_validate(
        {
            "id": uuid.uuid4(),
            "tenant_id": None,
            "definition_id": uuid.uuid4(),
            "project_id": uuid.uuid4(),
            "trigger_id": None,
            "project_branch_id": None,
            "run_key": "manual",
            "definition_version": 1,
            "trigger_reason": "manual",
            "status": status,
            "actor_id": None,
            "service_identity": None,
            "input_fingerprints": {},
            "output_assets": [],
            "aggregate_counts": {},
            "terminal_error_summary": "refused",
            "started_at": NOW,
            "completed_at": NOW,
            "created_at": NOW,
            "updated_at": NOW,
        }
    )
    return run.model_copy(update={"nodes": nodes})


def test_run_read_exposes_the_failed_step_code() -> None:
    other = _run_node(node_key="extract")
    run_state.mark_node_failed(other, now=NOW, message="boom", exc=RuntimeError("boom"))
    refused = _run_node()
    run_state.mark_node_failed(refused, now=NOW, message="refused", exc=_refusal())

    run = _run_read("failed", [_node_read(other), _node_read(refused)])

    dumped = run.model_dump()
    assert dumped["error_code"] == "ai_not_configured"


def test_run_read_has_no_code_for_other_failures() -> None:
    other = _run_node()
    run_state.mark_node_failed(other, now=NOW, message="boom", exc=RuntimeError("boom"))

    dumped = _run_read("failed", [_node_read(other)]).model_dump()

    assert dumped["error_code"] is None


# --- connector syncs -----------------------------------------------------


class _NullSession:
    def __enter__(self) -> "_NullSession":
        return self

    def __exit__(self, *args: Any) -> None:
        return None

    def add(self, _obj: Any) -> None:
        return None

    def commit(self) -> None:
        return None


class _TerminalSource:
    """A constructed source whose taxonomy calls every error terminal."""

    def categorize_error(self, exc: BaseException) -> Any:
        from backend.core.connectors.sources import ConnectorError
        from backend.core.connectors.sources.errors import ConnectorErrorKind

        return ConnectorError.from_kind(ConnectorErrorKind.NOT_IMPLEMENTED, message=str(exc))


def _sync_failure_details(
    exc: Exception, monkeypatch: pytest.MonkeyPatch, prior: dict[str, Any]
) -> dict[str, Any]:
    monkeypatch.setattr(sync_failure, "writable_connector", lambda _session, _cid: None)
    updates: list[dict[str, Any]] = []
    handle_connector_sync_failure(
        exc=exc,
        job_id=uuid.uuid4(),
        connector_id=uuid.uuid4(),
        source=_TerminalSource(),
        connector_type="firecrawl",
        sync_started_at=0.0,
        transient_failure_escalation_threshold=5,
        get_session=_NullSession,
        update_job=lambda _job_id, **kwargs: updates.append(kwargs),
        job_result_details=lambda _job_id: dict(prior),
        job_progress_counts=lambda _job_id: {},
        update_pipeline_connector_progress=lambda **kwargs: None,
        release_dispatch_lock_now=lambda: None,
        advance_pipeline_for_connector_job=lambda **kwargs: None,
        enqueue_retry=lambda args, delay: None,
        connector_job_retry_delay_seconds=lambda **kwargs: 30.0,
    )
    failed = [update for update in updates if update.get("status") == "failed"]
    assert len(failed) == 1
    return failed[0]["result_details"]


def test_failed_connector_sync_records_code(monkeypatch: pytest.MonkeyPatch) -> None:
    details = _sync_failure_details(_refusal(), monkeypatch, prior={})

    assert {key: details[key] for key in AI_CODE} == AI_CODE


def test_failed_connector_sync_clears_a_code_from_an_earlier_attempt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    details = _sync_failure_details(RuntimeError("HTTP 500"), monkeypatch, prior=dict(AI_CODE))

    assert {key: details[key] for key in AI_CODE} == NO_CODE


# --- ingestion jobs ------------------------------------------------------


class _JobSession(_NullSession):
    def get(self, _model: Any, _job_id: uuid.UUID) -> Any:
        return SimpleNamespace(project_id=uuid.uuid4(), started_by=uuid.uuid4())


class _RefusingPipeline:
    def __init__(self, exc: Exception) -> None:
        self._exc = exc

    async def process_file(self, **_kwargs: Any) -> Any:
        raise self._exc


def _upload_failure(exc: Exception) -> dict[str, Any]:
    updates: list[dict[str, Any]] = []
    loop = asyncio.new_event_loop()
    try:
        run_document_upload(
            str(uuid.uuid4()),
            "staging-key",
            "report.pdf",
            "application/pdf",
            refresh_settings=lambda: None,
            get_session=_JobSession,
            load_staging=lambda _key: b"%PDF",
            update_job=lambda _job_id, **kwargs: updates.append(kwargs),
            get_pipeline=lambda: _RefusingPipeline(exc),
            get_loop=lambda: loop,
            announce_documents_ingested=lambda *args, **kwargs: None,
        )
    finally:
        loop.close()
    return updates[-1]


def test_failed_document_upload_hands_its_error_to_update_job() -> None:
    refusal = _refusal()
    update = _upload_failure(refusal)

    assert update["status"] == "failed"
    assert update["failure"] is refusal


class _JobRowSession(_NullSession):
    def __init__(self, job: Any) -> None:
        self._job = job

    def get(self, _model: Any, _job_id: uuid.UUID, **_kwargs: Any) -> Any:
        return self._job


def _job_after_update(prior: dict[str, Any] | None, **kwargs: Any) -> Any:
    job = SimpleNamespace(status="running", result_details=prior, updated_at=None)
    worker_runtime.update_job(uuid.uuid4(), session_factory=lambda: _JobRowSession(job), **kwargs)
    return job


def test_update_job_records_the_code_of_a_failed_job() -> None:
    job = _job_after_update({"phase": "x"}, status="failed", failure=_refusal())

    assert job.result_details == {"phase": "x", **AI_CODE}


def test_update_job_clears_an_earlier_code_on_a_different_failure() -> None:
    job = _job_after_update(dict(AI_CODE), status="failed", failure=RuntimeError("disk full"))

    assert job.result_details == NO_CODE


def test_update_job_keeps_a_code_the_caller_set() -> None:
    job = _job_after_update(None, status="failed", result_details=dict(AI_CODE))

    assert job.result_details == AI_CODE


def test_update_job_leaves_codes_alone_on_other_writes() -> None:
    job = _job_after_update(dict(AI_CODE), status="running", processed_files=1)

    assert job.result_details == AI_CODE


def _job_read(status: str, result_details: dict[str, Any] | None) -> IngestionJobRead:
    return IngestionJobRead.model_validate(
        {
            "id": uuid.uuid4(),
            "project_id": uuid.uuid4(),
            "started_by": uuid.uuid4(),
            "status": status,
            "job_type": "upload",
            "total_files": 1,
            "processed_files": 0,
            "skipped_files": 0,
            "failed_files": 1,
            "error_message": "Upload failed: AINotConfiguredError",
            "result_details": result_details,
            "created_at": NOW,
            "updated_at": NOW,
        }
    )


def test_ingestion_job_read_exposes_code_of_a_failed_job() -> None:
    read = _job_read("failed", dict(AI_CODE))

    assert read.error_code == "ai_not_configured"


@pytest.mark.parametrize(
    ("status", "details"),
    [
        ("failed", dict(NO_CODE)),
        ("failed", None),
        # A retry that later succeeded keeps merged details; the code is stale.
        ("complete", dict(AI_CODE)),
    ],
)
def test_ingestion_job_read_has_no_code_otherwise(
    status: str, details: dict[str, Any] | None
) -> None:
    read = _job_read(status, details)

    assert read.error_code is None
