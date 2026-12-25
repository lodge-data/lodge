"""Worker hooks must never execute unpaid work when admission or requeue fails."""

import uuid
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from dramatiq.middleware import SkipMessage

from backend.modules.metering.admission import AdmissionRefused
from backend.workers import resource_metering


@pytest.mark.parametrize("requeue_fails", [False, True])
@pytest.mark.parametrize("actor_name", ["ordinary_job", "stop_model_deployment"])
@pytest.mark.parametrize(
    "cause", [AdmissionRefused("compute_ms"), RuntimeError("database offline")]
)
def test_admission_failure_always_skips_actor(monkeypatch, requeue_fails, actor_name, cause):
    @contextmanager
    def session():
        raise cause
        yield

    monkeypatch.setattr(resource_metering, "get_control_session", session)
    message = Mock(
        options={"tenant_id": str(uuid.uuid4())}, message_id="attempt", actor_name=actor_name
    )
    broker = SimpleNamespace(
        enqueue=Mock(side_effect=RuntimeError("broker offline") if requeue_fails else None)
    )
    middleware = resource_metering.ResourceMeteringMiddleware()
    with pytest.raises(SkipMessage):
        middleware.before_process_message(broker, message)
    assert message.fail.call_count == int(requeue_fails)
    broker.enqueue.assert_called_once()
    assert middleware._current.reservations == []


def test_non_connector_deferral_does_not_open_a_progress_session(monkeypatch):
    session_factory = Mock()
    monkeypatch.setattr(resource_metering, "get_control_session", session_factory)
    message = Mock(options={}, message_id="attempt", actor_name="advance_managed_pipeline_run")
    with pytest.raises(SkipMessage):
        resource_metering.ResourceMeteringMiddleware._defer(
            Mock(), message, {}, AdmissionRefused("compute_ms", "concurrency_exhausted")
        )
    session_factory.assert_not_called()


def test_admitted_worker_records_the_azure_execution_that_owns_its_reservations(monkeypatch):
    monkeypatch.setenv("CONTAINER_APP_JOB_NAME", "lodge-general-jobs")
    monkeypatch.setenv("CONTAINER_APP_JOB_EXECUTION_NAME", "lodge-general-jobs-test")
    tenant_id = uuid.uuid4()
    rows = [
        SimpleNamespace(id=uuid.uuid4(), metric="compute_ms", tenant_id=tenant_id, details={}),
        SimpleNamespace(id=uuid.uuid4(), metric="cpu_ms", tenant_id=tenant_id, details={}),
    ]
    session = Mock()

    @contextmanager
    def session_factory():
        yield session

    monkeypatch.setattr(resource_metering, "get_control_session", session_factory)
    monkeypatch.setattr(resource_metering, "admit_scoped_resources", lambda *args, **kwargs: rows)
    message = Mock(options={"tenant_id": str(tenant_id)}, message_id="attempt", actor_name="sync")
    resource_metering.ResourceMeteringMiddleware().before_process_message(Mock(), message)
    for row in rows:
        assert row.details["execution_owner"] == {
            "provider": "azure_container_apps",
            "job": "lodge-general-jobs",
            "execution": "lodge-general-jobs-test",
        }
    session.commit.assert_called_once()


def test_unidentified_worker_never_invents_an_execution_owner(monkeypatch):
    monkeypatch.delenv("CONTAINER_APP_JOB_NAME", raising=False)
    monkeypatch.delenv("CONTAINER_APP_JOB_EXECUTION_NAME", raising=False)
    monkeypatch.delenv("LODGE_VM_WORKER_EXECUTION", raising=False)
    assert resource_metering.azure_execution_owner() is None
    assert resource_metering.execution_owner() is None
    monkeypatch.setenv("CONTAINER_APP_JOB_NAME", "lodge-general-jobs")
    assert resource_metering.azure_execution_owner() is None


def test_vm_worker_uses_its_supervisor_owner_and_azure_identity_takes_precedence(
    monkeypatch, tmp_path
):
    from backend.core.ops.worker_owner_lock import create_owner_lock

    monkeypatch.delenv("CONTAINER_APP_JOB_NAME", raising=False)
    monkeypatch.delenv("CONTAINER_APP_JOB_EXECUTION_NAME", raising=False)
    monkeypatch.setattr(resource_metering.settings, "worker_recovery_lock_dir", str(tmp_path))
    with create_owner_lock(str(tmp_path)) as (token, fd):
        monkeypatch.setenv("LODGE_VM_WORKER_EXECUTION", token)
        assert resource_metering.execution_owner() is None
        monkeypatch.setenv("LODGE_VM_WORKER_OWNER_FD", str(fd))
        assert resource_metering.execution_owner() == {"provider": "docker_vm", "execution": token}
        monkeypatch.setenv("CONTAINER_APP_JOB_NAME", "lodge-general-jobs")
        monkeypatch.setenv("CONTAINER_APP_JOB_EXECUTION_NAME", "job-execution")
        assert resource_metering.execution_owner() == {
            "provider": "azure_container_apps",
            "job": "lodge-general-jobs",
            "execution": "job-execution",
        }
    monkeypatch.delenv("CONTAINER_APP_JOB_NAME")
    monkeypatch.delenv("CONTAINER_APP_JOB_EXECUTION_NAME")
    assert resource_metering.execution_owner() is None
