"""Repair the class of open cache commitments without rewriting their usage."""

import importlib
import uuid

import pytest

from backend.models.usage.admissions import UsageAdmission
from backend.modules.metering.admission import AdmissionRefused
from backend.modules.metering.resources import active_batch_jobs, admit_resources

pytestmark = pytest.mark.integration


def test_cache_classification_preserves_amounts_scope_and_unrelated_jobs(db_session, monkeypatch):
    migration = importlib.import_module("backend.migrations.versions.0755_serving_cache_job_slots")
    monkeypatch.setattr(migration.op, "execute", db_session.execute)
    rows = []
    for actor, actual, metric in [
        ("refresh_property_facet_summary_actor", None, "compute_ms"),
        ("refresh_property_facet_summary_actor", None, "cpu_ms"),
        ("refresh_property_facet_summary_actor", 12, "compute_ms"),
        ("advance_managed_pipeline_run", None, "compute_ms"),
    ]:
        row = UsageAdmission(
            operation_id=uuid.uuid4(),
            metric=metric,
            reserved=7,
            actual=actual,
            details={"kind": "job", "actor": actor, "message_id": "retained"},
        )
        db_session.add(row)
        rows.append(row)
    db_session.flush()
    before = {
        r.id: (r.reserved, r.actual, r.tenant_id, r.operation_id, r.started_at, r.status)
        for r in rows
    }
    assert active_batch_jobs(db_session, None) == 1
    migration.upgrade()
    migration.upgrade()
    db_session.expire_all()
    assert active_batch_jobs(db_session, None) == 1
    for index, row in enumerate(rows):
        db_session.refresh(row)
        assert before[row.id] == (
            row.reserved,
            row.actual,
            row.tenant_id,
            row.operation_id,
            row.started_at,
            row.status,
        )
        assert row.details["message_id"] == "retained"
        assert row.details["kind"] == ("serving" if index < 2 else "job")
    migration.downgrade()
    db_session.expire_all()
    assert active_batch_jobs(db_session, None) == 1
    assert all(row.details["kind"] == "job" for row in rows)
    assert all("serving_class_migration" not in row.details for row in rows)


def test_legacy_unclassified_commitments_still_hold_batch_slots(db_session, monkeypatch):
    from backend.config import settings

    monkeypatch.setattr(settings, "deployment_resource_limits", {"max_concurrent_jobs": 1})
    row = UsageAdmission(operation_id=uuid.uuid4(), metric="compute_ms", reserved=1, details={})
    db_session.add(row)
    db_session.flush()
    with pytest.raises(AdmissionRefused, match="concurrency_exhausted"):
        admit_resources(
            db_session,
            tenant_id=None,
            project_id=None,
            quantities={"compute_ms": 1},
            operation_id=uuid.uuid4(),
            kind="job",
        )


def test_old_worker_cache_class_does_not_reoccupy_a_batch_slot_during_roll(db_session, monkeypatch):
    from backend.config import settings

    monkeypatch.setattr(settings, "deployment_resource_limits", {"max_concurrent_jobs": 1})
    old = UsageAdmission(
        operation_id=uuid.uuid4(),
        metric="compute_ms",
        reserved=1,
        details={"kind": "job", "actor": "refresh_property_facet_summary_actor"},
    )
    db_session.add(old)
    db_session.flush()
    assert active_batch_jobs(db_session, None) == 0
    admitted = admit_resources(
        db_session,
        tenant_id=None,
        project_id=None,
        quantities={"compute_ms": 1},
        operation_id=uuid.uuid4(),
        kind="job",
    )
    assert len(admitted) == 1
    assert active_batch_jobs(db_session, None) == 1
    assert old.actual is None and old.reserved == 1
