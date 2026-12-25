"""An Azure ML model run reserves its worst-case cost as compute and settles what it cost."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone

import pytest
from sqlmodel import Session, select

from backend.config import settings
from backend.models.access.users import User
from backend.models.modeling.lifecycle import ModelComputeProfile, ModelRun
from backend.models.projects.projects import Project
from backend.models.tenants.tenants import Tenant
from backend.models.usage.admissions import UsageAdmission
from backend.modules.metering.compute_reservation import ComputeRefused
from backend.modules.metering.compute_units import azure_cost_compute_ms
from backend.modules.modeling.run_metering import (
    MODEL_RUN_KIND,
    reserve_model_run_compute,
    settle_finished_model_runs,
)
from backend.tests.support.model_inference_fixtures import _seed_ready_deployment
from backend.tests.support.model_inference_fixtures import model_actor as model_actor

pytestmark = pytest.mark.integration

#: Twenty minutes of a Standard_DS1_v2 at 73,000 micro-USD an hour.
RESERVED_MICROUSD = 24_334


@pytest.fixture(autouse=True)
def control_sessions_use_the_test_session(db_session: Session) -> None:
    """Reservations commit in a control session; here it is the test's own session."""
    from backend.core.db.session import set_session_factory

    class _Bound:
        def __enter__(self) -> Session:
            return db_session

        def __exit__(self, *_: object) -> None:
            return None

    set_session_factory(lambda: _Bound())


@pytest.fixture
def metered_tenant(db_session: Session, project: Project) -> Iterator[None]:
    """A compute allowance like every self-serve plan's, so reservations are recorded."""
    tenant = db_session.get(Tenant, project.tenant_id)
    previous = dict(tenant.settings_json or {})
    tenant.settings_json = {
        **previous,
        "resources": {
            "allowances": [
                {"metric": "compute_ms", "limit": 36_000_000, "overage_usd_per_unit": 0.3}
            ]
        },
    }
    db_session.commit()
    yield
    db_session.rollback()
    db_session.get(Tenant, project.tenant_id).settings_json = previous
    db_session.commit()


def _run_rows(session: Session, run_id: uuid.UUID) -> list[UsageAdmission]:
    return list(
        session.exec(
            select(UsageAdmission).where(
                UsageAdmission.details["model_run_id"].astext == str(run_id),
                UsageAdmission.details["kind"].astext == MODEL_RUN_KIND,
            )
        ).all()
    )


def _seeded_run(
    session: Session, project: Project, actor: User
) -> tuple[ModelRun, ModelComputeProfile]:
    _seed_ready_deployment(session, project=project, actor=actor)
    run = session.exec(select(ModelRun).where(ModelRun.project_id == project.id)).one()
    return run, session.get(ModelComputeProfile, run.compute_profile_id)


def test_azure_cost_converts_at_the_configured_unit_rate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "compute_unit_rate_microusd", 200_000)
    assert azure_cost_compute_ms(200_000) == 3_600_000
    assert azure_cost_compute_ms(0) == 0
    # A part of a millisecond still counts as one.
    assert azure_cost_compute_ms(1) == 18
    monkeypatch.setattr(settings, "compute_unit_rate_microusd", 100_000)
    assert azure_cost_compute_ms(200_000) == 7_200_000


@pytest.mark.usefixtures("metered_tenant")
def test_a_run_reserves_its_worst_case_and_settles_its_billed_cost(
    db_session: Session, project: Project, admin_user: User
) -> None:
    run, profile = _seeded_run(db_session, project, admin_user)
    run.actual_cost_microusd = 9_000
    run.accrued_cost_microusd = 11_000
    run.status = "running"
    db_session.add(run)
    db_session.commit()

    reserve_model_run_compute(
        run_id=run.id,
        tenant_id=project.tenant_id,
        project_id=project.id,
        profile=profile,
        reserved_cost_microusd=RESERVED_MICROUSD,
    )
    reserved = _run_rows(db_session, run.id)
    assert reserved and {row.actual for row in reserved} == {None}
    assert {row.reserved for row in reserved} == {azure_cost_compute_ms(RESERVED_MICROUSD)}
    assert project.tenant_id in {row.tenant_id for row in reserved}

    # A running run stays reserved.
    assert settle_finished_model_runs(db_session) == 0

    run.status = "succeeded"
    db_session.add(run)
    db_session.flush()
    assert settle_finished_model_runs(db_session) == len(reserved)
    db_session.expire_all()
    settled = _run_rows(db_session, run.id)
    # Azure's billed cost wins over the accrued rate-card cost.
    assert {row.actual for row in settled} == {azure_cost_compute_ms(9_000)}
    assert {row.status for row in settled} == {"completed"}


@pytest.mark.usefixtures("metered_tenant")
def test_a_failed_run_settles_its_accrued_cost_as_failed(
    db_session: Session, project: Project, admin_user: User
) -> None:
    run, profile = _seeded_run(db_session, project, admin_user)
    run.actual_cost_microusd = None
    run.accrued_cost_microusd = 4_000
    run.status = "failed"
    db_session.add(run)
    db_session.commit()

    reserve_model_run_compute(
        run_id=run.id,
        tenant_id=project.tenant_id,
        project_id=project.id,
        profile=profile,
        reserved_cost_microusd=RESERVED_MICROUSD,
    )
    settle_finished_model_runs(db_session)
    db_session.expire_all()
    settled = _run_rows(db_session, run.id)
    assert {row.actual for row in settled} == {azure_cost_compute_ms(4_000)}
    assert {row.status for row in settled} == {"failed"}


def test_a_reservation_whose_run_never_existed_settles_zero_after_an_hour(
    db_session: Session,
) -> None:
    now = datetime.now(timezone.utc)
    vanished, recent = (
        UsageAdmission(
            tenant_id=None,
            operation_id=uuid.uuid4(),
            metric="compute_ms",
            reserved=50_000,
            status="reserved",
            payer="lodge",
            started_at=started,
            details={"kind": MODEL_RUN_KIND, "model_run_id": str(uuid.uuid4())},
        )
        for started in (now - timedelta(hours=2), now - timedelta(minutes=1))
    )
    db_session.add_all([vanished, recent])
    db_session.flush()

    assert settle_finished_model_runs(db_session, now=now) == 1

    db_session.refresh(vanished)
    db_session.refresh(recent)
    assert vanished.actual == 0 and vanished.status == "failed"
    assert recent.actual is None


def test_a_restricted_organization_is_refused_before_azure_time_is_spent(
    db_session: Session, project: Project, admin_user: User
) -> None:
    run, profile = _seeded_run(db_session, project, admin_user)
    tenant = db_session.get(Tenant, project.tenant_id)
    tenant.billing_state = "restricted"
    db_session.commit()
    try:
        with pytest.raises(ComputeRefused) as refused:
            reserve_model_run_compute(
                run_id=uuid.uuid4(),
                tenant_id=project.tenant_id,
                project_id=project.id,
                profile=profile,
                reserved_cost_microusd=RESERVED_MICROUSD,
            )
        assert refused.value.status_code == 402
    finally:
        db_session.rollback()
        tenant = db_session.get(Tenant, project.tenant_id)
        tenant.billing_state = "active"
        db_session.commit()


@pytest.mark.usefixtures("metered_tenant")
def test_a_self_hosted_run_is_not_metered(
    db_session: Session, project: Project, admin_user: User
) -> None:
    run, profile = _seeded_run(db_session, project, admin_user)
    profile.provider = "self_hosted"

    reserve_model_run_compute(
        run_id=run.id,
        tenant_id=project.tenant_id,
        project_id=project.id,
        profile=profile,
        reserved_cost_microusd=RESERVED_MICROUSD,
    )
    assert _run_rows(db_session, run.id) == []
