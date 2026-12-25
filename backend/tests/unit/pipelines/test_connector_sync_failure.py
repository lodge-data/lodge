"""Connector sync interruption and escalation-accounting tests."""

from __future__ import annotations

import uuid
from typing import Any
from unittest.mock import Mock

import pytest

import backend.workers.connectors.sync_failure as sync_failure
from backend.workers.connectors.sync_actor import run_connector_sync_actor
from backend.workers.connectors.sync_failure import handle_connector_sync_failure


class _NullSession:
    def __enter__(self) -> "_NullSession":
        return self

    def __exit__(self, *args: Any) -> None:
        return None

    def add(self, _obj: Any) -> None:
        return None

    def commit(self) -> None:
        return None


def _run_failure(
    *,
    prior_attempts: int,
    counts_toward_escalation: bool,
    monkeypatch: pytest.MonkeyPatch,
    exc: Exception | None = None,
    source: Any = None,
) -> tuple[Any, list[dict], list[dict], list[tuple]]:
    monkeypatch.setattr(sync_failure, "writable_connector", lambda _session, _cid: None)
    job_updates: list[dict] = []
    progress_updates: list[dict] = []
    enqueued: list[tuple] = []
    result = handle_connector_sync_failure(
        exc=exc or TimeoutError("Connector sync interrupted by worker shutdown"),
        job_id=uuid.uuid4(),
        connector_id=uuid.uuid4(),
        source=source,
        connector_type="college_sports_data",
        sync_started_at=0.0,
        transient_failure_escalation_threshold=5,
        get_session=_NullSession,
        update_job=lambda job_id, **kwargs: job_updates.append(kwargs),
        job_result_details=lambda _job_id: {"transient_retry_attempts": prior_attempts},
        job_progress_counts=lambda _job_id: {},
        update_pipeline_connector_progress=lambda **kwargs: progress_updates.append(kwargs),
        release_dispatch_lock_now=lambda: None,
        advance_pipeline_for_connector_job=lambda **kwargs: None,
        enqueue_retry=lambda args, delay: enqueued.append((args, delay)),
        connector_job_retry_delay_seconds=lambda **kwargs: 30.0,
        counts_toward_escalation=counts_toward_escalation,
    )
    return result, job_updates, progress_updates, enqueued


def test_worker_shutdown_retry_does_not_consume_escalation_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """At the attempt cap, a shutdown interruption still resumes.

    Deploy restarts are platform-caused, so a long sync must survive any
    number of them without terminally failing on the fifth deploy.
    """
    result, job_updates, progress_updates, enqueued = _run_failure(
        prior_attempts=5,
        counts_toward_escalation=False,
        monkeypatch=monkeypatch,
    )

    assert result.keep_dispatch_lock_for_retry is True
    assert result.should_return is True
    assert len(enqueued) == 1
    retry_update = job_updates[0]
    assert retry_update["status"] == "running"
    assert retry_update["result_details"]["transient_retry_attempts"] == 5
    assert retry_update["result_details"]["phase"] == "retrying_transient_failure"
    assert "worker restart" in progress_updates[0]["message"]


def test_genuine_transient_failure_at_cap_still_escalates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result, job_updates, _progress_updates, enqueued = _run_failure(
        prior_attempts=5,
        counts_toward_escalation=True,
        monkeypatch=monkeypatch,
    )

    assert result.keep_dispatch_lock_for_retry is False
    assert enqueued == []
    assert job_updates[-1]["status"] == "failed"


@pytest.mark.parametrize("source_exists", [False, True])
def test_denied_connection_fails_without_transient_retry(monkeypatch, source_exists):
    from backend.core.connectors.security.accounts import denied

    source = Mock() if source_exists else None
    _, job_updates, _, enqueued = _run_failure(
        prior_attempts=0,
        counts_toward_escalation=True,
        monkeypatch=monkeypatch,
        exc=denied("Connection is not active. Reconnect before using it."),
        source=source,
    )
    assert enqueued == []
    assert job_updates[-1]["status"] == "failed"
    assert job_updates[-1]["result_details"]["error_kind"] == "permission_drift"
    assert job_updates[-1]["result_details"]["error_terminal"] is True
    assert "Reconnect" in job_updates[-1]["error_message"]
    if source is not None:
        source.categorize_error.assert_not_called()


def test_shutdown_interrupt_resumes_without_escalation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``Shutdown`` raised mid-sync lands in the non-escalating resume lane."""
    from dramatiq.middleware.shutdown import Shutdown

    import backend.workers.connectors.sync_setup as sync_setup

    def _raise_shutdown(**_kwargs: Any) -> None:
        raise Shutdown("worker stopping")

    monkeypatch.setattr(sync_setup, "load_connector_sync_setup", _raise_shutdown)
    monkeypatch.setattr(sync_failure, "writable_connector", lambda _session, _cid: None)

    job_updates: list[dict] = []
    enqueued: list[tuple] = []
    released: list[bool] = []
    run_connector_sync_actor(
        job_id=str(uuid.uuid4()),
        connector_id=str(uuid.uuid4()),
        retry_token=None,
        refresh_settings=lambda: None,
        get_session=_NullSession,
        get_pipeline=lambda: None,
        get_loop=lambda: None,
        update_job=lambda job_id, **kwargs: job_updates.append(kwargs),
        job_result_details=lambda _job_id: {},
        job_progress_counts=lambda _job_id: {},
        update_pipeline_connector_progress=lambda **kwargs: None,
        pipeline_source_progress_reporter=lambda **kwargs: None,
        announce_documents_ingested=lambda *args, **kwargs: None,
        release_dispatch_lock=lambda *args, **kwargs: released.append(True),
        advance_pipeline_for_connector_job=lambda **kwargs: None,
        connector_error_from_sync_result=lambda **kwargs: None,
        enqueue_retry=lambda args, delay: enqueued.append((args, delay)),
        connector_job_retry_delay_seconds=lambda **kwargs: 30.0,
        transient_failure_escalation_threshold=5,
        listing_progress_update_every_files=250,
        listing_progress_update_min_seconds=1.0,
        pipeline_node_progress_update_min_seconds=2.0,
    )

    assert len(enqueued) == 1
    retry_update = job_updates[0]
    assert retry_update["status"] == "running"
    # The interruption consumed no transient-retry attempt.
    assert retry_update["result_details"]["transient_retry_attempts"] == 0
    # The dispatch lock stays with the job so the resume owns it.
    assert released == []


@pytest.mark.parametrize("status", [400, 429])
def test_quickbooks_job_retains_full_diagnostics_for_failed_and_retrying_sync(monkeypatch, status):
    from backend.core.connectors.providers.quickbooks.client import QuickBooksError
    from backend.core.connectors.security.crypto import decrypt_credentials
    from backend.core.connectors.sources.quickbooks import QuickBooksSource

    fault = {"Fault": {"Error": [{"code": "2010", "Detail": "x" * 2500}]}}
    exc = QuickBooksError("Rejected", status_code=status, response=fault, intuit_tid="support-42")
    source = QuickBooksSource({"realm_id": "123"}, {})
    _, updates, _, retries = _run_failure(
        prior_attempts=0,
        counts_toward_escalation=True,
        monkeypatch=monkeypatch,
        exc=exc,
        source=source,
    )
    stored = updates[0]["result_details"]["quickbooks_error"]
    assert stored["intuit_tid"] == "support-42"
    assert "response" not in stored
    assert decrypt_credentials(stored["diagnostics_encrypted"]) == exc.diagnostics()
    assert bool(retries) == (status == 429)


@pytest.mark.parametrize(
    ("connector_type", "source_module", "source_class"),
    [
        ("hubspot", "backend.core.connectors.sources.hubspot", "HubSpotSource"),
        ("salesloft", "backend.core.connectors.sources.salesloft", "SalesloftSource"),
    ],
)
def test_rest_provider_job_retains_request_id_and_encrypted_response(
    monkeypatch, connector_type, source_module, source_class
):
    import importlib

    from backend.core.connectors.providers.rest_api import ProviderApiError
    from backend.core.connectors.security.crypto import decrypt_credentials

    source = getattr(importlib.import_module(source_module), source_class)({}, {})
    exc = ProviderApiError(
        "Rejected",
        provider=connector_type,
        status_code=400,
        response={"message": "contact data " * 300},
        request_id="corr-77",
    )
    _, updates, _, retries = _run_failure(
        prior_attempts=0,
        counts_toward_escalation=True,
        monkeypatch=monkeypatch,
        exc=exc,
        source=source,
    )
    stored = updates[0]["result_details"][f"{connector_type}_error"]
    assert stored["request_id"] == "corr-77"
    assert stored["status_code"] == 400
    assert "response" not in stored
    assert decrypt_credentials(stored["diagnostics_encrypted"]) == exc.diagnostics()
    assert not retries
