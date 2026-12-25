"""Pipelines own when a connection syncs; the connection holds no schedule."""

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from backend.models.connectors.configs import ConnectorConfig
from backend.models.connectors.ingestion_jobs import IngestionJob
from backend.models.pipelines import (
    ManagedPipelineDefinitionCreate,
    ManagedPipelineDefinitionUpdate,
    ManagedPipelineNodeSpec,
    ManagedPipelineTriggerSpec,
)
from backend.modules.managed_pipelines.definitions.service import (
    create_pipeline_definition,
    update_pipeline_definition,
)
from backend.modules.managed_pipelines.definitions.state import definition_triggers
from backend.modules.managed_pipelines.dispatch.triggers import (
    dispatch_due_pipeline_triggers as _dispatch_due_pipeline_triggers,
)
from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError
from backend.tests.support.pipeline_actors import (  # noqa: F401
    as_pipeline_worker,
    pipeline_actor_scope,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("pipeline_actor_scope")]
dispatch_due_pipeline_triggers = as_pipeline_worker(_dispatch_due_pipeline_triggers)


def _recorder(calls):
    def start(*_args, **kwargs):
        calls.append(kwargs)
        return SimpleNamespace(
            id=uuid.uuid4(), tenant_id=None, actor_id=None, project_branch_id=None
        )

    return start


def _other_connector(session, connector):
    other = ConnectorConfig(
        tenant_id=connector.tenant_id,
        project_id=connector.project_id,
        connector_type=connector.connector_type,
        display_name="Other Drive",
        credentials_encrypted=connector.credentials_encrypted,
        status="active",
        config_json={},
    )
    session.add(other)
    session.commit()
    return other


def _scheduled_pipeline(
    session, connector, project, admin_user, *, name, trigger_config, other_connector=None
):
    other_id = (other_connector or connector).id
    return create_pipeline_definition(
        session,
        project=project,
        actor_id=admin_user.id,
        body=ManagedPipelineDefinitionCreate(
            project_id=project.id,
            name=name,
            nodes=[
                ManagedPipelineNodeSpec(
                    node_key="sync_source",
                    node_type="connector_sync",
                    config={"connector_id": str(connector.id), "dispatch_mode": "pipeline"},
                ),
                ManagedPipelineNodeSpec(
                    node_key="other_root",
                    node_type="connector_sync",
                    config={"connector_id": str(other_id), "dispatch_mode": "pipeline"},
                ),
            ],
            triggers=[
                ManagedPipelineTriggerSpec(
                    trigger_key="schedule",
                    trigger_type="interval",
                    config=trigger_config,
                    next_fire_at=datetime.now(timezone.utc) - timedelta(minutes=1),
                )
            ],
        ),
    )


def test_a_schedule_starts_at_its_named_steps(db_session, connector, project, admin_user):
    definition = _scheduled_pipeline(
        db_session,
        connector,
        project,
        admin_user,
        name="Scoped schedule",
        trigger_config={"interval_minutes": 15, "start_node_keys": ["sync_source"]},
    )
    calls = []
    result = dispatch_due_pipeline_triggers(db_session, start_pipeline_run_fn=_recorder(calls))
    assert result.dispatched_runs == 1
    assert calls[0]["definition_id"] == definition.id
    assert calls[0]["trigger_reason"] == "interval"
    assert calls[0]["start_node_keys"] == ["sync_source"]
    [trigger] = definition_triggers(db_session, definition.id)
    assert trigger.next_fire_at > datetime.now(timezone.utc)
    update_pipeline_definition(
        db_session,
        project=project,
        definition_id=definition.id,
        body=ManagedPipelineDefinitionUpdate(description="still scheduled"),
        actor_id=admin_user.id,
    )


def test_a_saved_connection_label_becomes_start_steps(db_session, connector, project, admin_user):
    other = _other_connector(db_session, connector)
    definition = _scheduled_pipeline(
        db_session,
        connector,
        project,
        admin_user,
        name="Labelled schedule",
        trigger_config={"interval_minutes": 15, "connector_id": str(connector.id)},
        other_connector=other,
    )
    [trigger] = definition_triggers(db_session, definition.id)
    assert trigger.config == {"interval_minutes": 15, "start_node_keys": ["sync_source"]}

    # A save of a pipeline still holding the label (as the previous release
    # stored it) keeps the same scope and drops the label.
    update_pipeline_definition(
        db_session,
        project=project,
        definition_id=definition.id,
        body=ManagedPipelineDefinitionUpdate(
            triggers=[
                ManagedPipelineTriggerSpec(
                    trigger_key="schedule",
                    trigger_type="cron",
                    config={"schedule": "0 9 * * *", "connector_id": str(other.id)},
                )
            ]
        ),
        actor_id=admin_user.id,
    )
    [trigger] = definition_triggers(db_session, definition.id)
    assert trigger.config == {"schedule": "0 9 * * *", "start_node_keys": ["other_root"]}


def test_a_label_no_step_syncs_is_refused_on_save(db_session, connector, project, admin_user):
    with pytest.raises(ManagedPipelineValidationError, match="no step of this pipeline syncs"):
        _scheduled_pipeline(
            db_session,
            connector,
            project,
            admin_user,
            name="Stray label",
            trigger_config={"interval_minutes": 15, "connector_id": str(uuid.uuid4())},
        )


def _store_legacy_label(db_session, definition, config):
    """Write a trigger as the previous release stores it, bypassing the save path."""
    [trigger] = definition_triggers(db_session, definition.id)
    trigger.config = config
    trigger.next_fire_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    db_session.add(trigger)
    db_session.flush()
    return trigger


def test_a_stored_label_starts_only_that_connections_steps(
    db_session, connector, project, admin_user
):
    other = _other_connector(db_session, connector)
    definition = _scheduled_pipeline(
        db_session,
        connector,
        project,
        admin_user,
        name="Stored label",
        trigger_config={"interval_minutes": 15},
        other_connector=other,
    )
    _store_legacy_label(
        db_session, definition, {"interval_minutes": 15, "connector_id": str(other.id)}
    )
    calls = []
    result = dispatch_due_pipeline_triggers(db_session, start_pipeline_run_fn=_recorder(calls))
    assert result.dispatched_runs == 1
    assert calls[0]["start_node_keys"] == ["other_root"]


def test_a_stored_label_no_step_syncs_never_runs_the_whole_pipeline(
    db_session, connector, project, admin_user
):
    definition = _scheduled_pipeline(
        db_session,
        connector,
        project,
        admin_user,
        name="Stored stray label",
        trigger_config={"interval_minutes": 15},
    )
    trigger = _store_legacy_label(
        db_session, definition, {"interval_minutes": 15, "connector_id": str(uuid.uuid4())}
    )

    def unexpected(*args, **kwargs):
        pytest.fail("A schedule naming a connection no step syncs must not start")

    now = datetime.now(timezone.utc)
    result = dispatch_due_pipeline_triggers(db_session, now=now, start_pipeline_run_fn=unexpected)
    assert result.dispatched_runs == 0
    assert trigger.next_fire_at > now


def test_many_pipelines_may_schedule_the_same_connection(
    db_session, connector, project, admin_user
):
    first = _scheduled_pipeline(
        db_session,
        connector,
        project,
        admin_user,
        name="Hourly",
        trigger_config={"interval_minutes": 60},
    )
    second = _scheduled_pipeline(
        db_session,
        connector,
        project,
        admin_user,
        name="Daily",
        trigger_config={"interval_minutes": 1440},
    )
    assert first.id != second.id


@pytest.mark.parametrize("interval", [4, 43201])
def test_interval_bounds_still_apply(db_session, connector, project, admin_user, interval):
    with pytest.raises(ManagedPipelineValidationError, match="interval_minutes must be between"):
        _scheduled_pipeline(
            db_session,
            connector,
            project,
            admin_user,
            name="Out of bounds",
            trigger_config={"interval_minutes": interval},
        )


@pytest.mark.parametrize(
    ("status", "kind", "expected"),
    [
        ("active", None, 1),
        ("disconnected", None, 0),
        ("error", "config_invalid", 0),
        ("error", "rate_limited", 1),
    ],
)
def test_scheduled_runs_keep_connection_safeguards(
    db_session, connector, project, admin_user, status, kind, expected
):
    _scheduled_pipeline(
        db_session,
        connector,
        project,
        admin_user,
        name="Guarded",
        trigger_config={"interval_minutes": 15},
    )
    connector.status = status
    connector.last_error_kind = kind
    db_session.add(connector)
    db_session.flush()
    calls = []
    result = dispatch_due_pipeline_triggers(db_session, start_pipeline_run_fn=_recorder(calls))
    assert result.dispatched_runs == expected
    assert len(calls) == expected


@pytest.mark.parametrize(
    ("status", "kind"),
    [("disconnected", None), ("error", "config_invalid"), ("error", "auth_revoked")],
)
def test_a_broken_connection_moves_its_schedule_on_instead_of_sticking(
    db_session, connector, project, admin_user, status, kind
):
    definition = _scheduled_pipeline(
        db_session,
        connector,
        project,
        admin_user,
        name="Broken",
        trigger_config={"interval_minutes": 15},
    )
    connector.status = status
    connector.last_error_kind = kind
    db_session.add(connector)
    db_session.flush()
    now = datetime.now(timezone.utc)

    result = dispatch_due_pipeline_triggers(
        db_session, start_pipeline_run_fn=_recorder([]), now=now
    )

    assert result.dispatched_runs == 0
    (trigger,) = definition_triggers(db_session, definition.id)
    # Due again at its next slot, not every tick from a time in the past.
    assert trigger.next_fire_at == now + timedelta(minutes=15)


def test_a_broken_connection_does_not_starve_healthy_schedules(
    db_session, connector, project, admin_user
):
    broken = _other_connector(db_session, connector)
    _scheduled_pipeline(
        db_session,
        broken,
        project,
        admin_user,
        name="Broken",
        trigger_config={"interval_minutes": 15},
        other_connector=broken,
    )
    broken.status = "error"
    broken.last_error_kind = "config_invalid"
    db_session.add(broken)
    db_session.flush()
    healthy = _scheduled_pipeline(
        db_session,
        connector,
        project,
        admin_user,
        name="Healthy",
        trigger_config={"interval_minutes": 15},
    )
    (healthy_trigger,) = definition_triggers(db_session, healthy.id)
    healthy_trigger.next_fire_at = datetime.now(timezone.utc) - timedelta(seconds=30)
    db_session.add(healthy_trigger)
    db_session.flush()

    # With room for one candidate a tick, the held schedule is first and must
    # step aside so the healthy one runs on the next tick.
    calls = []
    first = dispatch_due_pipeline_triggers(
        db_session, start_pipeline_run_fn=_recorder(calls), limit=1
    )
    second = dispatch_due_pipeline_triggers(
        db_session, start_pipeline_run_fn=_recorder(calls), limit=1
    )

    assert (first.dispatched_runs, second.dispatched_runs) == (0, 1)
    assert calls[0]["definition_id"] == healthy.id


def test_a_broken_sibling_does_not_hold_a_schedule_scoped_to_another_connection(
    db_session, connector, project, admin_user
):
    sibling = _other_connector(db_session, connector)
    definition = _scheduled_pipeline(
        db_session,
        connector,
        project,
        admin_user,
        name="Two connections",
        trigger_config={"interval_minutes": 15, "start_node_keys": ["sync_source"]},
        other_connector=sibling,
    )
    sibling.status = "error"
    sibling.last_error_kind = "config_invalid"
    db_session.add(sibling)
    db_session.flush()
    calls = []

    result = dispatch_due_pipeline_triggers(db_session, start_pipeline_run_fn=_recorder(calls))

    # The run starts at the healthy connection's step and never touches the sibling.
    assert result.dispatched_runs == 1
    assert calls[0]["definition_id"] == definition.id
    assert calls[0]["start_node_keys"] == ["sync_source"]


def test_a_broken_connection_still_holds_a_schedule_that_runs_it(
    db_session, connector, project, admin_user
):
    sibling = _other_connector(db_session, connector)
    _scheduled_pipeline(
        db_session,
        connector,
        project,
        admin_user,
        name="Whole pipeline",
        trigger_config={"interval_minutes": 15},
        other_connector=sibling,
    )
    sibling.status = "error"
    sibling.last_error_kind = "config_invalid"
    db_session.add(sibling)
    db_session.flush()

    def unexpected(*args, **kwargs):
        pytest.fail("A run that syncs a broken connection must not start")

    result = dispatch_due_pipeline_triggers(db_session, start_pipeline_run_fn=unexpected)
    assert result.dispatched_runs == 0


def test_a_busy_connection_keeps_its_schedule_due(db_session, connector, project, admin_user):
    definition = _scheduled_pipeline(
        db_session,
        connector,
        project,
        admin_user,
        name="Busy",
        trigger_config={"interval_minutes": 15},
    )
    (trigger,) = definition_triggers(db_session, definition.id)
    due_at = trigger.next_fire_at
    db_session.add(
        IngestionJob(
            project_id=project.id,
            tenant_id=project.tenant_id,
            started_by=admin_user.id,
            connector_id=connector.id,
            job_type="connector_sync",
            status="running",
        )
    )
    db_session.flush()

    dispatch_due_pipeline_triggers(db_session, start_pipeline_run_fn=_recorder([]))

    (trigger,) = definition_triggers(db_session, definition.id)
    # It runs as soon as the sync finishes, not a whole interval later.
    assert trigger.next_fire_at == due_at


def test_a_sync_in_flight_is_not_doubled_by_a_schedule(db_session, connector, project, admin_user):
    _scheduled_pipeline(
        db_session,
        connector,
        project,
        admin_user,
        name="In flight",
        trigger_config={"interval_minutes": 15},
    )
    db_session.add(
        IngestionJob(
            project_id=project.id,
            tenant_id=project.tenant_id,
            started_by=admin_user.id,
            connector_id=connector.id,
            job_type="connector_sync",
            status="running",
        )
    )
    db_session.flush()

    def unexpected(*args, **kwargs):
        pytest.fail("An in-flight sync must not dispatch again")

    assert (
        dispatch_due_pipeline_triggers(db_session, start_pipeline_run_fn=unexpected).dispatched_runs
        == 0
    )


def _failing(db_session, connector, *, failures, minutes_ago, retry_not_before=None):
    now = datetime.now(timezone.utc)
    connector.status = "error" if failures >= 5 else "active"
    connector.last_error_kind = "rate_limited"
    connector.consecutive_failures = failures
    connector.last_error_at = now - timedelta(minutes=minutes_ago)
    connector.retry_not_before = retry_not_before
    db_session.add(connector)
    db_session.flush()
    return now


def test_a_failing_connection_backs_its_schedules_off_exponentially(
    db_session, connector, project, admin_user
):
    definition = _scheduled_pipeline(
        db_session,
        connector,
        project,
        admin_user,
        name="Backing off",
        trigger_config={"interval_minutes": 15},
    )
    # Two failures on a 15-minute schedule: wait 60 minutes from the last one.
    now = _failing(db_session, connector, failures=2, minutes_ago=20)
    calls = []
    result = dispatch_due_pipeline_triggers(
        db_session, now=now, start_pipeline_run_fn=_recorder(calls)
    )
    assert result.dispatched_runs == 0 and calls == []
    [trigger] = definition_triggers(db_session, definition.id)
    assert abs((trigger.next_fire_at - (now + timedelta(minutes=40))).total_seconds()) < 5

    # Past the backoff it starts again.
    later = now + timedelta(minutes=41)
    trigger.next_fire_at = later - timedelta(seconds=1)
    db_session.add(trigger)
    db_session.flush()
    result = dispatch_due_pipeline_triggers(
        db_session, now=later, start_pipeline_run_fn=_recorder(calls)
    )
    assert result.dispatched_runs == 1


def test_backoff_is_capped_at_a_day(db_session, connector, project, admin_user):
    definition = _scheduled_pipeline(
        db_session,
        connector,
        project,
        admin_user,
        name="Capped",
        trigger_config={"interval_minutes": 60},
    )
    now = _failing(db_session, connector, failures=4, minutes_ago=0)
    dispatch_due_pipeline_triggers(db_session, now=now, start_pipeline_run_fn=_recorder([]))
    [trigger] = definition_triggers(db_session, definition.id)
    assert trigger.next_fire_at <= now + timedelta(minutes=1440, seconds=5)


def test_backoff_counts_only_the_connections_a_schedule_starts(
    db_session, connector, project, admin_user
):
    failing = _other_connector(db_session, connector)
    definition = _scheduled_pipeline(
        db_session,
        connector,
        project,
        admin_user,
        name="Healthy branch",
        trigger_config={"interval_minutes": 15, "start_node_keys": ["sync_source"]},
        other_connector=failing,
    )
    now = _failing(db_session, failing, failures=3, minutes_ago=1)
    calls = []
    result = dispatch_due_pipeline_triggers(
        db_session, now=now, start_pipeline_run_fn=_recorder(calls)
    )
    # The failing connection is synced by a step this schedule does not run.
    assert result.dispatched_runs == 1
    assert calls[0]["start_node_keys"] == ["sync_source"]

    [trigger] = definition_triggers(db_session, definition.id)
    trigger.config = {"interval_minutes": 15, "start_node_keys": ["other_root"]}
    trigger.next_fire_at = now - timedelta(seconds=1)
    db_session.add(trigger)
    db_session.flush()
    calls.clear()
    result = dispatch_due_pipeline_triggers(
        db_session, now=now, start_pipeline_run_fn=_recorder(calls)
    )
    assert result.dispatched_runs == 0 and calls == []
    assert trigger.next_fire_at > now


def test_a_provider_retry_after_postpones_schedules(db_session, connector, project, admin_user):
    definition = _scheduled_pipeline(
        db_session,
        connector,
        project,
        admin_user,
        name="Retry after",
        trigger_config={"interval_minutes": 15},
    )
    now = datetime.now(timezone.utc)
    retry_at = now + timedelta(hours=3)
    _failing(db_session, connector, failures=0, minutes_ago=0, retry_not_before=retry_at)
    calls = []
    dispatch_due_pipeline_triggers(db_session, now=now, start_pipeline_run_fn=_recorder(calls))
    assert calls == []
    [trigger] = definition_triggers(db_session, definition.id)
    assert trigger.next_fire_at == retry_at
