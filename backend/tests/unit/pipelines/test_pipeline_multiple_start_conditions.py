"""A pipeline can hold several start conditions, each starting its own steps."""

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from backend.models.connectors.configs import ConnectorConfig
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
from backend.modules.managed_pipelines.definitions.state import (
    definition_triggers,
    rows_to_trigger_specs,
)
from backend.modules.managed_pipelines.dispatch.triggers import (
    dispatch_due_pipeline_triggers as _dispatch_due_pipeline_triggers,
)
from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError
from backend.modules.managed_pipelines.external_triggers import create_external_delivery
from backend.tests.support.pipeline_actors import (  # noqa: F401
    as_pipeline_worker,
    pipeline_actor_scope,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("pipeline_actor_scope")]
dispatch_due_pipeline_triggers = as_pipeline_worker(_dispatch_due_pipeline_triggers)

_WEBHOOK_CONFIG = {
    "payload_schema": {"type": "object", "properties": {}, "additionalProperties": True},
    "test_payload": {},
    "start_node_keys": ["games"],
}


def _recorder(calls):
    def start(*_args, **kwargs):
        calls.append(kwargs)
        return SimpleNamespace(
            id=uuid.uuid4(), tenant_id=None, actor_id=None, project_branch_id=None
        )

    return start


def _second_connector(session, connector):
    other = ConnectorConfig(
        tenant_id=connector.tenant_id,
        project_id=connector.project_id,
        connector_type=connector.connector_type,
        display_name="Players",
        credentials_encrypted=connector.credentials_encrypted,
        status="active",
        config_json={},
    )
    session.add(other)
    session.commit()
    return other


def _pipeline(session, connector, project, admin_user, triggers):
    other = _second_connector(session, connector)
    return create_pipeline_definition(
        session,
        project=project,
        actor_id=admin_user.id,
        body=ManagedPipelineDefinitionCreate(
            project_id=project.id,
            name="Two schedules",
            nodes=[
                ManagedPipelineNodeSpec(
                    node_key="games",
                    node_type="connector_sync",
                    config={"connector_id": str(connector.id), "dispatch_mode": "pipeline"},
                ),
                ManagedPipelineNodeSpec(
                    node_key="players",
                    node_type="connector_sync",
                    config={"connector_id": str(other.id), "dispatch_mode": "pipeline"},
                ),
            ],
            triggers=triggers,
        ),
    )


def _schedule(key, minutes, start_node_keys, *, due):
    return ManagedPipelineTriggerSpec(
        trigger_key=key,
        trigger_type="interval",
        config={"interval_minutes": minutes, "start_node_keys": start_node_keys},
        next_fire_at=datetime.now(timezone.utc)
        + (-timedelta(minutes=1) if due else timedelta(hours=1)),
    )


def _specs(session, definition_id):
    return rows_to_trigger_specs(definition_triggers(session, definition_id))


def _trigger(session, definition_id, trigger_key):
    return next(
        row for row in definition_triggers(session, definition_id) if row.trigger_key == trigger_key
    )


def _save_triggers(session, project, definition, admin_user, specs):
    update_pipeline_definition(
        session,
        project=project,
        definition_id=definition.id,
        body=ManagedPipelineDefinitionUpdate(triggers=specs),
        actor_id=admin_user.id,
    )


def _specs_without(session, definition_id, trigger_key):
    return [spec for spec in _specs(session, definition_id) if spec.trigger_key != trigger_key]


def test_two_schedules_each_start_their_own_steps(db_session, connector, project, admin_user):
    definition = _pipeline(
        db_session,
        connector,
        project,
        admin_user,
        [
            _schedule("hourly_games", 60, ["games"], due=True),
            _schedule("daily_players", 1440, ["players"], due=True),
        ],
    )

    calls = []
    result = dispatch_due_pipeline_triggers(db_session, start_pipeline_run_fn=_recorder(calls))

    assert result.dispatched_runs == 2
    triggers = {row.trigger_key: row for row in definition_triggers(db_session, definition.id)}
    by_trigger = {call["trigger_id"]: call for call in calls}
    assert by_trigger[triggers["hourly_games"].id]["start_node_keys"] == ["games"]
    assert by_trigger[triggers["daily_players"].id]["start_node_keys"] == ["players"]
    assert len({call["run_key"] for call in calls}) == 2
    now = datetime.now(timezone.utc)
    assert now + timedelta(minutes=55) < triggers["hourly_games"].next_fire_at
    assert triggers["hourly_games"].next_fire_at < now + timedelta(minutes=65)
    assert triggers["daily_players"].next_fire_at > now + timedelta(hours=23)


def test_only_the_due_schedule_fires(db_session, connector, project, admin_user):
    definition = _pipeline(
        db_session,
        connector,
        project,
        admin_user,
        [
            _schedule("hourly_games", 60, ["games"], due=True),
            _schedule("daily_players", 1440, ["players"], due=False),
        ],
    )
    waiting = _trigger(db_session, definition.id, "daily_players")
    waiting_fire_at = waiting.next_fire_at

    calls = []
    result = dispatch_due_pipeline_triggers(db_session, start_pipeline_run_fn=_recorder(calls))

    assert result.dispatched_runs == 1
    assert calls[0]["start_node_keys"] == ["games"]
    db_session.refresh(waiting)
    assert waiting.next_fire_at == waiting_fire_at


def test_removing_one_condition_keeps_the_other_as_it_was(
    db_session, connector, project, admin_user
):
    definition = _pipeline(
        db_session,
        connector,
        project,
        admin_user,
        [
            _schedule("hourly_games", 60, ["games"], due=False),
            _schedule("daily_players", 1440, ["players"], due=False),
        ],
    )
    kept_before = _trigger(db_session, definition.id, "hourly_games")
    kept_id, kept_fire_at = kept_before.id, kept_before.next_fire_at

    _save_triggers(
        db_session,
        project,
        definition,
        admin_user,
        _specs_without(db_session, definition.id, "daily_players"),
    )

    [kept] = definition_triggers(db_session, definition.id)
    assert (kept.id, kept.trigger_key, kept.next_fire_at) == (
        kept_id,
        "hourly_games",
        kept_fire_at,
    )


@pytest.mark.parametrize("change", ["remove", "retype"])
def test_a_webhook_that_received_calls_cannot_be_removed(
    db_session, connector, project, admin_user, change
):
    definition = _pipeline(
        db_session,
        connector,
        project,
        admin_user,
        [
            _schedule("hourly_games", 60, ["games"], due=False),
            ManagedPipelineTriggerSpec(
                trigger_key="scores_feed",
                trigger_type="webhook",
                display_name="Scores feed",
                config=_WEBHOOK_CONFIG,
            ),
        ],
    )
    webhook = _trigger(db_session, definition.id, "scores_feed")
    create_external_delivery(
        db_session,
        trigger=webhook,
        definition=definition,
        event_id="evt-1",
        payload={},
        payload_sha256="0" * 64,
    )
    db_session.commit()
    if change == "remove":
        specs = _specs_without(db_session, definition.id, "scores_feed")
    else:
        specs = [
            spec.model_copy(update={"trigger_type": "manual", "config": {}})
            if spec.trigger_key == "scores_feed"
            else spec
            for spec in _specs(db_session, definition.id)
        ]

    with pytest.raises(ManagedPipelineValidationError, match="Turn it off instead"):
        _save_triggers(db_session, project, definition, admin_user, specs)
    db_session.rollback()
    assert {row.trigger_key for row in definition_triggers(db_session, definition.id)} == {
        "hourly_games",
        "scores_feed",
    }


def test_a_webhook_with_no_calls_is_removed(db_session, connector, project, admin_user):
    definition = _pipeline(
        db_session,
        connector,
        project,
        admin_user,
        [
            _schedule("hourly_games", 60, ["games"], due=False),
            ManagedPipelineTriggerSpec(
                trigger_key="scores_feed",
                trigger_type="webhook",
                config=_WEBHOOK_CONFIG,
            ),
        ],
    )
    _save_triggers(
        db_session,
        project,
        definition,
        admin_user,
        _specs_without(db_session, definition.id, "scores_feed"),
    )
    assert [row.trigger_key for row in definition_triggers(db_session, definition.id)] == [
        "hourly_games"
    ]
