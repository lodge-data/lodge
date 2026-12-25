"""A pipeline's monthly compute estimate comes from its own runs' metered compute."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlmodel import Session

from backend.core.middleware.tenant_context import tenant_scope
from backend.models.pipelines.definitions import (
    ManagedPipelineDefinition,
    ManagedPipelineTrigger,
)
from backend.models.pipelines.runs import ManagedPipelineRun
from backend.models.projects.projects import Project
from backend.models.usage.admissions import UsageAdmission
from backend.modules.managed_pipelines.schedule_compute_estimate import (
    AVERAGE_MONTH,
    cron_runs_per_month,
    estimate_schedule_compute,
)
from backend.modules.metering.admission import reserve, settle
from backend.modules.metering.pipeline_run_attribution import (
    current_pipeline_run_id,
    set_current_pipeline_run_id,
)
from backend.modules.metering.presets import STARTER_PRESET
from backend.workers.pipeline_run_attribution import PipelineRunAttributionMiddleware

pytestmark = pytest.mark.integration

HOUR_MS = 3_600_000
NOW = datetime(2026, 11, 8, 12, 0, tzinfo=timezone.utc)
DAILY_RUNS_PER_MONTH = AVERAGE_MONTH / timedelta(days=1)


@pytest.fixture(autouse=True)
def _unpriced_default_policy(monkeypatch):
    from backend.config import settings

    monkeypatch.setattr(settings, "default_tenant_resource_limits", None)


@pytest.fixture
def workspace(db_session: Session, provisioned_tenant, admin_user):
    # Pipeline rows sit behind row-level security on the definition, so the
    # whole test runs inside the workspace tenant's scope.
    with tenant_scope(provisioned_tenant.id):
        yield _workspace(db_session, provisioned_tenant, admin_user)


def _workspace(db_session: Session, provisioned_tenant, admin_user) -> SimpleNamespace:
    project = Project(
        id=uuid.uuid4(),
        tenant_id=provisioned_tenant.id,
        name="Estimate project",
        owner_id=admin_user.id,
    )
    db_session.add(project)
    db_session.flush()
    return SimpleNamespace(tenant=provisioned_tenant, project=project)


def _price_compute(db_session: Session, tenant) -> None:
    tenant.settings_json = {
        **(tenant.settings_json or {}),
        "resources": STARTER_PRESET.resources.model_dump(mode="json"),
    }
    db_session.add(tenant)
    db_session.flush()


def _definition(db_session: Session, workspace, *triggers: tuple[str, dict, bool]):
    definition = ManagedPipelineDefinition(
        tenant_id=workspace.tenant.id,
        project_id=workspace.project.id,
        name="Estimate " + uuid.uuid4().hex[:8],
        triggers_enabled=False,
    )
    db_session.add(definition)
    db_session.flush()
    for index, (trigger_type, config, enabled) in enumerate(triggers):
        db_session.add(
            ManagedPipelineTrigger(
                tenant_id=workspace.tenant.id,
                definition_id=definition.id,
                project_id=workspace.project.id,
                trigger_key=f"{trigger_type}-{index}",
                trigger_type=trigger_type,
                display_name=trigger_type,
                config=config,
                enabled=enabled,
            )
        )
    db_session.flush()
    return definition


def _run(db_session: Session, definition, *, status: str = "succeeded") -> ManagedPipelineRun:
    run = ManagedPipelineRun(
        tenant_id=definition.tenant_id,
        project_id=definition.project_id,
        definition_id=definition.id,
        definition_version=1,
        run_key=uuid.uuid4().hex,
        trigger_reason="manual",
        status=status,
        created_at=datetime.now(timezone.utc) - timedelta(minutes=10),
        started_at=datetime.now(timezone.utc) - timedelta(minutes=10),
        completed_at=datetime.now(timezone.utc),
    )
    db_session.add(run)
    db_session.flush()
    return run


def _meter(db_session: Session, run, tenant_id, compute_ms: int | None) -> UsageAdmission:
    """One worker attempt of ``run``, admitted the way the worker middleware does."""
    set_current_pipeline_run_id(run.id)
    try:
        row = reserve(
            db_session,
            tenant_id=tenant_id,
            metric="compute_ms",
            quantity=1,
            limit=None,
            since=datetime(2020, 1, 1, tzinfo=timezone.utc),
            operation_id=uuid.uuid4(),
        )
    finally:
        set_current_pipeline_run_id(None)
    if compute_ms is not None:
        settle(db_session, admission_id=row.id, tenant_id=tenant_id, actual=compute_ms)
    return row


DAILY_CRON = ("cron", {"schedule": "0 9 * * *", "timezone": "UTC"}, True)


def test_no_run_gives_no_estimate(db_session, workspace):
    definition = _definition(db_session, workspace, DAILY_CRON)

    estimate = estimate_schedule_compute(db_session, definition, now=NOW)

    assert estimate.status == "not_run_yet"
    assert estimate.scheduled_runs_per_month == pytest.approx(DAILY_RUNS_PER_MONTH, rel=0.01)
    assert estimate.vcpu_hours_per_run is None
    assert estimate.monthly_vcpu_hours is None
    assert estimate.monthly_usd is None


def test_failed_runs_do_not_count(db_session, workspace):
    definition = _definition(db_session, workspace, DAILY_CRON)
    run = _run(db_session, definition, status="failed")
    _meter(db_session, run, workspace.tenant.id, HOUR_MS)

    assert estimate_schedule_compute(db_session, definition, now=NOW).status == "not_run_yet"


def test_cron_run_on_priced_tenant(db_session, workspace):
    _price_compute(db_session, workspace.tenant)
    definition = _definition(db_session, workspace, DAILY_CRON)
    run = _run(db_session, definition)
    # Two attempts of the run: 1.5 + 0.5 vCPU-hours.
    _meter(db_session, run, workspace.tenant.id, int(1.5 * HOUR_MS))
    _meter(db_session, run, workspace.tenant.id, int(0.5 * HOUR_MS))
    # The deployment-scope twin of each admission must not double the total.
    _meter(db_session, run, None, 2 * HOUR_MS)
    # Another run's compute is not this run's.
    other = _run(db_session, _definition(db_session, workspace))
    _meter(db_session, other, workspace.tenant.id, 9 * HOUR_MS)

    estimate = estimate_schedule_compute(db_session, definition, now=NOW)

    assert estimate.status == "estimated"
    assert estimate.runs_measured == 1
    assert estimate.vcpu_hours_per_run == pytest.approx(2.0)
    assert estimate.monthly_vcpu_hours == pytest.approx(2.0 * DAILY_RUNS_PER_MONTH, rel=0.01)
    assert estimate.usd_per_vcpu_hour == pytest.approx(0.30)
    assert estimate.monthly_usd == pytest.approx(0.6 * DAILY_RUNS_PER_MONTH, rel=0.01)


def test_interval_run_on_unpriced_tenant(db_session, workspace):
    definition = _definition(
        db_session,
        workspace,
        ("interval", {"interval_minutes": 60}, True),
        # Disabled and event triggers add no scheduled runs.
        ("interval", {"interval_minutes": 1}, False),
        ("webhook", {"payload_schema": {"type": "object"}}, True),
    )
    first = _run(db_session, definition)
    second = _run(db_session, definition)
    _meter(db_session, first, workspace.tenant.id, HOUR_MS // 10)
    _meter(db_session, second, workspace.tenant.id, 3 * HOUR_MS // 10)

    estimate = estimate_schedule_compute(db_session, definition, now=NOW)

    hourly_runs = AVERAGE_MONTH / timedelta(hours=1)
    assert estimate.status == "estimated"
    assert estimate.runs_measured == 2
    assert estimate.scheduled_runs_per_month == pytest.approx(hourly_runs)
    assert estimate.vcpu_hours_per_run == pytest.approx(0.2)
    assert estimate.monthly_vcpu_hours == pytest.approx(0.2 * hourly_runs)
    assert estimate.usd_per_vcpu_hour is None
    assert estimate.monthly_usd is None


def test_unmeasured_runs_give_no_estimate(db_session, workspace):
    definition = _definition(db_session, workspace, DAILY_CRON)
    _run(db_session, definition)
    # A run whose compute is still unsettled is partial, so it is left out.
    partial = _run(db_session, definition)
    _meter(db_session, partial, workspace.tenant.id, HOUR_MS)
    _meter(db_session, partial, workspace.tenant.id, None)

    estimate = estimate_schedule_compute(db_session, definition, now=NOW)

    assert estimate.status == "not_measured"
    assert estimate.monthly_vcpu_hours is None


def test_measured_run_without_schedule(db_session, workspace):
    definition = _definition(db_session, workspace, ("manual", {}, True))
    run = _run(db_session, definition)
    _meter(db_session, run, workspace.tenant.id, HOUR_MS)

    estimate = estimate_schedule_compute(db_session, definition, now=NOW)

    assert estimate.status == "no_schedule"
    assert estimate.vcpu_hours_per_run == pytest.approx(1.0)
    assert estimate.scheduled_runs_per_month == 0
    assert estimate.monthly_vcpu_hours is None


def test_cron_rates():
    assert cron_runs_per_month("0 0 1 * *", "UTC", now=NOW) == pytest.approx(1.0, rel=0.01)
    # Frequent schedules are measured over a shorter window, not a year of fires.
    every_minute = AVERAGE_MONTH / timedelta(minutes=1)
    assert cron_runs_per_month("* * * * *", "UTC", now=NOW) == pytest.approx(every_minute)
    # Weekdays at 9 in Chicago, across DST changes.
    weekdays = cron_runs_per_month("0 9 * * 1-5", "America/Chicago", now=NOW)
    assert weekdays == pytest.approx(DAILY_RUNS_PER_MONTH * 5 / 7, rel=0.02)
    assert cron_runs_per_month("not a cron", "UTC", now=NOW) == 0
    assert cron_runs_per_month("0 0 30 2 *", "UTC", now=NOW) == 0


def test_worker_middleware_carries_the_run():
    middleware = PipelineRunAttributionMiddleware()
    run_id = uuid.uuid4()
    named = SimpleNamespace(options={"pipeline_run_id": str(run_id)})
    unnamed = SimpleNamespace(options={})

    middleware.before_process_message(None, named)
    assert current_pipeline_run_id() == run_id
    middleware.before_enqueue(None, unnamed, 0)
    assert unnamed.options["pipeline_run_id"] == str(run_id)
    # A message that names its own run keeps it.
    own_run = SimpleNamespace(options={"pipeline_run_id": str(uuid.uuid4())})
    middleware.before_enqueue(None, own_run, 0)
    assert own_run.options["pipeline_run_id"] != str(run_id)
    middleware.after_process_message(None, named)
    assert current_pipeline_run_id() is None

    middleware.before_process_message(None, SimpleNamespace(options={"pipeline_run_id": "x"}))
    assert current_pipeline_run_id() is None
    middleware.before_enqueue(None, unnamed := SimpleNamespace(options={}), 0)
    assert "pipeline_run_id" not in unnamed.options


def test_route_reads_the_estimate(admin_client, db_session, project):
    definition = ManagedPipelineDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Route estimate",
    )
    db_session.add(definition)
    db_session.commit()

    response = admin_client.get(
        f"/api/admin/pipelines/definitions/{definition.id}/schedule-compute-estimate"
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "not_run_yet"
    assert body["scheduled_runs_per_month"] == 0
    assert body["monthly_usd"] is None
