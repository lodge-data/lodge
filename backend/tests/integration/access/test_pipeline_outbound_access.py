"""Real pipeline dispatch and delivery recheck the run's current export authority."""

import uuid
from datetime import datetime, timezone
from unittest.mock import Mock

import pytest
from sqlmodel import select

from backend.core.middleware.principal_context import AccessPrincipal
from backend.models.pipelines import (
    ManagedPipelineDefinition,
    ManagedPipelineNode,
    ManagedPipelineRun,
    ManagedPipelineRunNode,
    ManagedPipelineWritebackEffect,
)
from backend.modules.managed_pipelines.actor_access import run_actor
from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError
from backend.modules.managed_pipelines.graph.execution import ExecutionNode
from backend.modules.managed_pipelines.node_roles import ONTOLOGY_ENTITIES_ROLE
from backend.modules.managed_pipelines.runtime import writeback
from backend.modules.managed_pipelines.runtime.connector_writeback import PAYLOAD_KEY
from backend.modules.permissions.data_access.store import replace_principal_grants
from backend.tests.api.access.test_data_access_operation_writes import _target
from backend.tests.support.guest_access import (
    define_dimension,
    owner_role,
    restrict_operation,
)
from backend.tests.support.pipeline_writebacks import _persist_notification_run

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _acting_person(project, db_session):
    from backend.core.middleware.principal_context import principal_scope
    from backend.core.middleware.tenant_context import tenant_scope

    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(project.owner_id))),
    ):
        yield


def _pipeline(session, project, source, target):
    config = {
        "destination": "email",
        "delivery_destination": "ops@example.test",
        "from_address": "alerts@example.test",
        "upstream_node_key": "query",
        "review_required": False,
    }
    current = _persist_notification_run(session, project, config=config)
    session.add(
        ManagedPipelineNode(
            tenant_id=project.tenant_id,
            project_id=project.id,
            definition_id=current.definition_id,
            node_key="query",
            node_type="ontology_query",
            display_name="Query",
            config={},
            dependencies=[],
        )
    )
    query = ManagedPipelineRunNode(
        tenant_id=project.tenant_id,
        project_id=project.id,
        run_id=current.run_id,
        definition_id=current.definition_id,
        node_key="query",
        node_type="ontology_query",
        status="succeeded",
        output_assets=[
            {
                "asset_kind": "primitive_asset_bundle",
                "role": ONTOLOGY_ENTITIES_ROLE,
                "rows": [{"entity_id": str(source.id), "properties": {"status": "Private value"}}],
            }
        ],
    )
    session.add(query)
    session.flush()
    from backend.modules.managed_pipelines.runtime.snapshot_access import capture_snapshot

    query.output_assets = [
        capture_snapshot(
            session,
            project,
            query,
            query.output_assets[0],
            actor_id=project.owner_id,
            sources=[
                {
                    "asset_kind": "entity",
                    "asset_id": str(source.id),
                    "properties": ["canonical_name", "entity_type", "status"],
                }
            ],
            parents=[],
        )
    ]
    session.add(query)
    session.commit()
    if target == "connector_write":
        config.update(
            connector_id=str(uuid.uuid4()),
            connector_type="quickbooks",
            record_type="Vendor",
            operation="create",
            record_key="record",
        )
    node = ExecutionNode(
        node_key=current.node_key,
        node_type=target,
        config=config,
        dependencies=[{"node_key": "query"}],
        enabled=True,
    )
    return current, node, {"query": query, current.node_key: current}


@pytest.mark.parametrize("target", ["notification", "connector_write"])
@pytest.mark.parametrize("field", [None, "status"])
@pytest.mark.parametrize("actorless", [False, True])
def test_dispatch_and_delivery_refuse_export_restrictions(
    db_session, project, monkeypatch, target, field, actorless
):
    source = _target(db_session, project)
    current, node, nodes = _pipeline(db_session, project, source, target)
    if actorless:
        run = db_session.get(ManagedPipelineRun, current.run_id)
        run.actor_id = None
        db_session.add(run)
        db_session.commit()
    defined = define_dimension(db_session, project, "outbound", ["approved"])
    restrict_operation(
        db_session, defined, "entity", source.id, "export", "approved", property_name=field
    )
    db_session.commit()
    send = Mock()
    monkeypatch.setattr(writeback, "send_email", send)
    monkeypatch.setattr(
        "backend.modules.managed_pipelines.runtime.connector_writeback.writeback_spec",
        lambda *args, **kwargs: {"record": {"name": "Value"}},
    )

    def dispatch():
        return writeback.dispatch_writeback_node(
            db_session,
            project=project,
            definition_node=node,
            run_node=current,
            run_nodes=nodes,
            actor_id=project.owner_id,
            now=datetime.now(timezone.utc),
        )

    with pytest.raises(ManagedPipelineValidationError, match="cannot export"):
        dispatch()
    assert not db_session.exec(select(ManagedPipelineWritebackEffect)).all()
    principal = AccessPrincipal("user", str(project.owner_id))
    grant_id = uuid.uuid4()
    with owner_role(db_session):
        replace_principal_grants(
            db_session,
            project.id,
            principal,
            source_kind="direct",
            source_id=grant_id,
            key_ids=[defined.keys["approved"]],
        )
    db_session.commit()
    dispatch()
    db_session.commit()
    effect = db_session.exec(select(ManagedPipelineWritebackEffect)).one()
    assert effect.payload["source_refs"][0]["snapshot"]["node_id"] == str(nodes["query"].id)
    assert effect.payload["snapshot_access"]["node_id"] == str(current.id)
    assert (PAYLOAD_KEY in effect.payload) is (target == "connector_write")
    with owner_role(db_session):
        replace_principal_grants(
            db_session, project.id, principal, source_kind="direct", source_id=grant_id, key_ids=[]
        )
    db_session.commit()
    result = writeback.dispatch_approved_effects(db_session)
    assert result.sent == 0 and result.failed == 1
    assert effect.status == "failed" and "cannot export" in effect.last_error
    send.assert_not_called()


@pytest.mark.parametrize("saved_actor", ["missing", "inactive"])
def test_actorless_or_inactive_runs_use_the_current_definition_owner(
    db_session, project, normal_user, saved_actor
):
    current = _persist_notification_run(db_session, project, config={})
    run = db_session.get(ManagedPipelineRun, current.run_id)
    definition = db_session.get(ManagedPipelineDefinition, current.definition_id)
    definition.owner_id = project.owner_id
    normal_user.tenant_id = project.tenant_id
    normal_user.is_active = False
    db_session.add(normal_user)
    run.actor_id = None if saved_actor == "missing" else normal_user.id
    db_session.add_all([run, definition])
    db_session.commit()
    assert run_actor(db_session, project, run) == project.owner_id
    definition.owner_id = normal_user.id
    db_session.add(definition)
    db_session.commit()
    with pytest.raises(ManagedPipelineValidationError, match="Reassign this pipeline's owner"):
        run_actor(db_session, project, run)
    from backend.modules.managed_pipelines.runs.execution import advance_pipeline_run

    blocked = advance_pipeline_run(db_session, project=project, run_id=run.id)
    db_session.commit()
    db_session.refresh(blocked)
    assert blocked.status == "blocked" and blocked.completed_at is not None
    assert "Reassign this pipeline's owner" in blocked.terminal_error_summary
    db_session.refresh(current)
    assert current.status == "blocked"
    assert current.error_samples[0]["kind"] == "owner_required"
