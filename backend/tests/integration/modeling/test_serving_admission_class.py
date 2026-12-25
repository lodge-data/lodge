"""The serving admission class keeps projection refreshes out of the batch-job queue.

Oct 9 2026: a long data build held every job slot of a tenant, so each
summary-projection refresh was deferred 60 s at a time and a public app read a
cold cache. Serving work is admitted past the concurrent-job ceiling, and
nothing else about admission is relaxed.
"""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.models.tenants.tenants import Tenant
from backend.modules.metering.admission import AdmissionRefused
from backend.modules.metering.resources import SERVING_JOB_KIND, admit_scoped_resources
from backend.workers.resource_metering import SERVING_ACTORS, admission_kind

pytestmark = pytest.mark.integration


def _tenant(db_session: Session, slug: str, resources: dict) -> Tenant:
    tenant = Tenant(name=slug, slug=slug, settings_json={"resources": resources})
    db_session.add(tenant)
    db_session.flush()
    return tenant


def _admit(db_session: Session, tenant: Tenant, kind: str):
    return admit_scoped_resources(
        db_session,
        tenant_id=tenant.id,
        project_id=None,
        quantities={"compute_ms": 1},
        operation_id=uuid.uuid4(),
        kind=kind,
    )


def test_serving_work_is_admitted_while_batch_jobs_hold_every_slot(db_session: Session) -> None:
    tenant = _tenant(db_session, "serving-class-slots", {"max_concurrent_jobs": 1})
    _admit(db_session, tenant, "job")

    with pytest.raises(AdmissionRefused) as refused:
        _admit(db_session, tenant, "job")
    assert refused.value.reason == "concurrency_exhausted"

    rows = _admit(db_session, tenant, SERVING_JOB_KIND)
    assert {row.metric for row in rows} == {"compute_ms"}
    assert all(row.details["kind"] == SERVING_JOB_KIND for row in rows)


def test_serving_work_is_still_counted_against_the_tenant_allowance(db_session: Session) -> None:
    tenant = _tenant(
        db_session,
        "serving-class-allowance",
        {"allowances": [{"metric": "compute_ms", "limit": 1, "period": "total"}]},
    )
    _admit(db_session, tenant, SERVING_JOB_KIND)

    with pytest.raises(AdmissionRefused) as refused:
        _admit(db_session, tenant, SERVING_JOB_KIND)
    assert refused.value.metric == "compute_ms"


def test_serving_work_is_refused_for_an_inactive_tenant(db_session: Session) -> None:
    tenant = _tenant(db_session, "serving-class-suspended", {})
    tenant.status = "suspended"
    db_session.flush()

    with pytest.raises(AdmissionRefused) as refused:
        _admit(db_session, tenant, SERVING_JOB_KIND)
    assert refused.value.reason == "tenant_unavailable"


def test_only_the_projection_refresh_actor_qualifies_for_the_serving_class() -> None:
    assert SERVING_ACTORS == {
        "refresh_summary_projection",
        "refresh_read_cache_project",
        "refresh_property_facet_summary_actor",
    }
    for actor in SERVING_ACTORS:
        assert admission_kind(actor) == SERVING_JOB_KIND
    for other in ("materialize_table", "agent_task", "advance_managed_pipeline_run"):
        assert admission_kind(other) == "job"


def test_serving_work_does_not_consume_batch_slots_but_retains_its_commitment(db_session):
    from datetime import datetime, timezone

    from backend.modules.metering.admission import committed_usage, settle

    tenant = _tenant(db_session, "serving-independent-slots", {"max_concurrent_jobs": 1})
    serving = _admit(db_session, tenant, SERVING_JOB_KIND)
    _admit(db_session, tenant, "operation")
    job = _admit(db_session, tenant, "job")
    with pytest.raises(AdmissionRefused, match="concurrency_exhausted"):
        _admit(db_session, tenant, "job")
    since = datetime(2020, 1, 1, tzinfo=timezone.utc)
    assert committed_usage(db_session, tenant_id=tenant.id, metric="compute_ms", since=since) == (
        0,
        3,
    )
    for row in job:
        settle(db_session, admission_id=row.id, tenant_id=row.tenant_id, actual=5)
    _admit(db_session, tenant, "job")
    assert all(row.actual is None and row.reserved == 1 for row in serving)


def test_serving_commitments_still_block_batch_work_at_its_allowance(db_session):
    tenant = _tenant(
        db_session,
        "serving-budget-shared",
        {
            "max_concurrent_jobs": 1,
            "allowances": [{"metric": "compute_ms", "limit": 1, "period": "total"}],
        },
    )
    _admit(db_session, tenant, SERVING_JOB_KIND)
    with pytest.raises(AdmissionRefused) as refused:
        _admit(db_session, tenant, "job")
    assert refused.value.reason == "allowance_exhausted"
