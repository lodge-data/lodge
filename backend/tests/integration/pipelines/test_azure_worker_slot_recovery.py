"""Azure recovery requires exact terminal execution evidence and durable audit."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import httpx
import pytest
from sqlmodel import Session, select

from backend.models.audit.logs import AuditLog
from backend.models.usage.admissions import UsageAdmission
from backend.modules.metering.admission import reserve
from backend.modules.metering.azure_worker_recovery import recover_one_worker_slot
from backend.modules.metering.resources import active_batch_jobs

pytestmark = pytest.mark.integration
_MODULE = "backend.modules.metering.azure_worker_recovery"
_SUBSCRIPTION = "11111111-1111-4111-8111-111111111111"
_OWNER = {"provider": "azure_container_apps", "job": "lodge-general-jobs", "execution": "job-abc"}
_RESOURCE = (
    f"/subscriptions/{_SUBSCRIPTION}/resourceGroups/LODGE/providers/Microsoft.App/jobs/"
    "lodge-general-jobs/executions/job-abc"
)


@pytest.fixture
def configure(monkeypatch):
    from backend.config import settings

    monkeypatch.setattr(settings, "worker_recovery_azure_subscription_id", _SUBSCRIPTION)
    monkeypatch.setattr(settings, "worker_recovery_azure_resource_group", "LODGE")
    monkeypatch.setattr(settings, "worker_recovery_azure_jobs", "lodge-general-jobs")
    monkeypatch.setattr(
        f"{_MODULE}._credential",
        lambda: SimpleNamespace(get_token=lambda *_: SimpleNamespace(token="token")),
    )


def _admission(session: Session, tenant_id: uuid.UUID, owner: dict = _OWNER) -> UsageAdmission:
    row = reserve(
        session,
        tenant_id=tenant_id,
        metric="compute_ms",
        quantity=1,
        limit=None,
        since=datetime(2020, 1, 1, tzinfo=timezone.utc),
        operation_id=uuid.uuid4(),
        details={
            "kind": "job",
            "actor": "process_connector_sync",
            "message_id": str(uuid.uuid4()),
            "execution_owner": owner,
        },
    )
    session.commit()
    return row


def _response(monkeypatch, *, status="Stopped", resource_id=_RESOURCE, code=200):
    def get(url, **kwargs):
        assert url == f"https://management.azure.com{_RESOURCE}"
        assert kwargs["follow_redirects"] is False
        assert kwargs["trust_env"] is False
        return httpx.Response(
            code,
            json={"id": resource_id, "properties": {"status": status}},
            request=httpx.Request("GET", url),
        )

    monkeypatch.setattr(f"{_MODULE}.httpx.get", get)


@pytest.mark.parametrize("status", ["Succeeded", "Failed", "Stopped"])
def test_terminal_execution_releases_only_concurrency(db_session, configure, monkeypatch, status):
    tenant = uuid.uuid4()
    row = _admission(db_session, tenant)
    _response(monkeypatch, status=status)
    assert recover_one_worker_slot(db_session) == 1
    db_session.refresh(row)
    assert row.actual is None and row.status == "uncertain"
    assert active_batch_jobs(db_session, tenant) == 0
    audit = db_session.exec(
        select(AuditLog).where(
            AuditLog.target_id == str(row.id),
            AuditLog.event_type == "system.usage.worker_slot_released",
        )
    ).one()
    assert _RESOURCE in audit.details["evidence"] and status in audit.details["evidence"]


@pytest.mark.parametrize(
    ("status", "resource_id", "code"),
    [
        ("Running", _RESOURCE, 200),
        ("Degraded", _RESOURCE, 200),
        ("Stopped", _RESOURCE + "-different", 200),
        ("Stopped", _RESOURCE, 403),
        ("Stopped", _RESOURCE, 404),
    ],
)
def test_unverified_execution_never_releases(
    db_session, configure, monkeypatch, status, resource_id, code
):
    tenant = uuid.uuid4()
    row = _admission(db_session, tenant)
    _response(monkeypatch, status=status, resource_id=resource_id, code=code)
    assert recover_one_worker_slot(db_session) == 0
    db_session.refresh(row)
    assert row.actual is None and active_batch_jobs(db_session, tenant) == 1


@pytest.mark.parametrize(
    "owner",
    [
        {**_OWNER, "execution": "../another/execution"},
        {**_OWNER, "job": "unapproved-job"},
    ],
)
def test_unknown_identity_is_not_sent_to_azure(db_session, configure, monkeypatch, owner):
    tenant = uuid.uuid4()
    _admission(db_session, tenant, owner)
    monkeypatch.setattr(f"{_MODULE}.httpx.get", lambda *_a, **_k: pytest.fail("unexpected request"))
    assert recover_one_worker_slot(db_session) == 0
    assert active_batch_jobs(db_session, tenant) == 1


def test_changed_owner_during_lookup_is_not_released(db_session, configure, monkeypatch):
    tenant = uuid.uuid4()
    row = _admission(db_session, tenant)

    def changed(_resource_id):
        row.details = {**row.details, "execution_owner": {**_OWNER, "execution": "job-new"}}
        db_session.add(row)
        db_session.commit()
        return "Stopped"

    monkeypatch.setattr(f"{_MODULE}._terminal_status", changed)
    assert recover_one_worker_slot(db_session) == 0
    assert active_batch_jobs(db_session, tenant) == 1


def test_settled_admission_during_lookup_is_not_released(db_session, configure, monkeypatch):
    tenant = uuid.uuid4()
    row = _admission(db_session, tenant)

    def settled(_resource_id):
        row.actual = 1
        row.status = "completed"
        db_session.add(row)
        db_session.commit()
        return "Stopped"

    monkeypatch.setattr(f"{_MODULE}._terminal_status", settled)
    assert recover_one_worker_slot(db_session) == 0
    db_session.refresh(row)
    assert row.actual == 1 and row.status == "completed"
    assert row.details.get("concurrency_released") is not True


def test_running_execution_does_not_starve_another_execution(db_session, configure, monkeypatch):
    tenant = uuid.uuid4()
    first = _admission(db_session, tenant)
    second = _admission(db_session, tenant, {**_OWNER, "execution": "job-second"})
    checked = []

    def status(resource_id):
        checked.append(resource_id)
        return "Stopped" if resource_id.endswith("job-second") else None

    monkeypatch.setattr(f"{_MODULE}._terminal_status", status)
    assert recover_one_worker_slot(db_session) == 0
    assert recover_one_worker_slot(db_session) == 1
    db_session.refresh(first)
    db_session.refresh(second)
    assert first.details.get("concurrency_released") is not True
    assert second.details.get("concurrency_released") is True
    assert checked == [_RESOURCE, _RESOURCE.replace("job-abc", "job-second")]


def test_stopped_execution_releases_its_slots_in_one_check(db_session, configure, monkeypatch):
    tenant = uuid.uuid4()
    rows = [_admission(db_session, tenant) for _ in range(4)]
    _response(monkeypatch)
    assert recover_one_worker_slot(db_session) == 4
    assert active_batch_jobs(db_session, tenant) == 0
    for row in rows:
        db_session.refresh(row)
        assert row.actual is None and row.details["concurrency_released"] is True


def test_failed_audit_rolls_back_release(db_session, configure, monkeypatch):
    tenant = uuid.uuid4()
    row = _admission(db_session, tenant)
    _response(monkeypatch)
    monkeypatch.setattr(
        "backend.modules.metering.reconcile.record_event",
        lambda **_kwargs: (_ for _ in ()).throw(RuntimeError("audit unavailable")),
    )
    with pytest.raises(RuntimeError, match="audit unavailable"):
        recover_one_worker_slot(db_session)
    db_session.refresh(row)
    assert row.actual is None and active_batch_jobs(db_session, tenant) == 1
