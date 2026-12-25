"""Pipeline action history keeps the operation export boundary."""

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.auth.api_key_origin import api_key_origin_scope
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.api_keys import ApiKey
from backend.models.access.users import User
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.models.pipelines.runs import ManagedPipelineRun
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines import ontology_operation_runtime
from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError
from backend.modules.managed_pipelines.graph.execution import ExecutionNode
from backend.modules.managed_pipelines.runtime.snapshot_access import require_output_snapshot
from backend.tests.integration.access.test_ontology_query_node_access import _export
from backend.tests.support.guest_access import define_dimension, owner_role, restrict_operation
from backend.tests.support.pipeline_writebacks import _persist_notification_run
from backend.tests.unit.pipelines.test_rule_function_worker import _function_rule


@pytest.fixture
def action(db_session, project, admin_user, monkeypatch):
    from backend.modules.ontology.operations import execution_run_kind

    monkeypatch.setattr(execution_run_kind, "dispatch_operation_execution", lambda **_: None)
    run = _function_rule(db_session, project, admin_user)
    run.parameters = {"decision": "dispatch"}
    run.result = {"adapter": "function", "result": {"message": "ready"}}
    db_session.add(run)
    db_session.flush()
    return run


def test_action_source_exports_complete_action_records(
    db_session: Session, project: Project, action: OntologyOperationRun
) -> None:
    rows = _export(db_session, project, {"record_kind": "actions"})
    (row,) = [item for item in rows if item["id"] == str(action.id)]
    assert row["parameters"] == {"decision": "dispatch"}
    assert row["result"]["result"] == {"message": "ready"}


def test_action_source_excludes_actions_without_export_access(
    db_session: Session, project: Project, action: OntologyOperationRun
) -> None:
    defined = define_dimension(db_session, project, "action-export", ["allowed"])
    restrict_operation(db_session, defined, "ontology_operation", action.id, "export", "allowed")
    assert str(action.id) not in {
        row["id"] for row in _export(db_session, project, {"record_kind": "actions"})
    }


def test_action_source_refuses_to_silently_truncate(
    db_session: Session, project: Project, action: OntologyOperationRun
) -> None:
    another = OntologyOperationRun(
        id=uuid.uuid4(),
        project_id=project.id,
        tenant_id=project.tenant_id,
        operation_type_id=action.operation_type_id,
        target_entity_id=action.target_entity_id,
        status="draft",
    )
    db_session.add(another)
    db_session.flush()
    with pytest.raises(ManagedPipelineValidationError, match="configured limit of 1;") as raised:
        _export(db_session, project, {"record_kind": "actions", "limit": 1})
    assert "Raise limit (maximum 50,000)" in str(raised.value)
    assert len(_export(db_session, project, {"record_kind": "actions", "limit": 2})) == 2


def test_action_source_refuses_an_oversized_history(db_session, project, action, monkeypatch):
    from backend.modules.managed_pipelines import ontology_action_source

    monkeypatch.setattr(ontology_action_source, "_MAX_ACTION_HISTORY_BYTES", 64)
    with pytest.raises(ManagedPipelineValidationError, match="size limit"):
        _export(db_session, project, {"record_kind": "actions"})


def test_action_source_selects_a_time_window(db_session, project, action):
    another = OntologyOperationRun(
        id=uuid.uuid4(),
        project_id=project.id,
        tenant_id=project.tenant_id,
        operation_type_id=action.operation_type_id,
        target_entity_id=action.target_entity_id,
        status="draft",
        created_at=action.created_at + timedelta(days=1),
    )
    db_session.add(another)
    db_session.flush()
    rows = _export(
        db_session,
        project,
        {
            "record_kind": "actions",
            "created_from": action.created_at.isoformat(),
            "created_before": another.created_at.isoformat(),
        },
    )
    assert [row["id"] for row in rows] == [str(action.id)]
    with pytest.raises(ManagedPipelineValidationError, match="time zone"):
        _export(db_session, project, {"record_kind": "actions", "created_from": "2026-01-01"})


def test_saved_action_output_rechecks_its_target_export_access(
    db_session, project, action, monkeypatch
):
    actor = AccessPrincipal("user", str(project.owner_id))
    with tenant_scope(project.tenant_id), principal_scope(actor):
        node = _persist_notification_run(db_session, project, config={})
        with owner_role(db_session):
            node.node_type = "ontology_query"
            node.node_key = "actions"
            db_session.add(node)
            db_session.flush()
        ontology_operation_runtime.dispatch_ontology_operation_node(
            db_session,
            project=project,
            definition_node=ExecutionNode(
                node_key="actions",
                node_type="ontology_query",
                config={"record_kind": "actions"},
                dependencies=[],
                enabled=True,
            ),
            run_node=node,
            run_nodes={"actions": node},
            actor_id=project.owner_id,
            now=datetime.now(timezone.utc),
        )
        asset = node.output_assets[0]
        assert asset["role"] == "ontology_operation_runs"
        require_output_snapshot(db_session, node, asset, operation="export")
        from backend.core.authz import resolver

        class ObjectReader:
            capabilities = frozenset({"asset.read.content", "ontology.data.read"})

            def can(self, capability):
                return capability in self.capabilities

        with monkeypatch.context() as patch:
            patch.setattr(
                resolver, "resolve_project_authz", lambda *_args, **_kwargs: ObjectReader()
            )
            with pytest.raises(ManagedPipelineValidationError, match="no longer available"):
                require_output_snapshot(db_session, node, asset, operation="read")
        defined = define_dimension(db_session, project, "later-export", ["allowed"])
        restrict_operation(
            db_session, defined, "entity", action.target_entity_id, "export", "allowed"
        )
        with pytest.raises(ManagedPipelineValidationError, match="cannot export"):
            require_output_snapshot(db_session, node, asset, operation="export")


@pytest.mark.parametrize("action_status", [None, "failed"])
def test_action_history_respects_origin_and_current_api_key_scope(
    db_session, project, action, action_status
):
    actor = AccessPrincipal("user", str(project.owner_id))
    with tenant_scope(project.tenant_id), principal_scope(actor):
        with owner_role(db_session):
            owner = db_session.get(User, project.owner_id)
            key = ApiKey(
                tenant_id=owner.tenant_id,
                user_id=project.owner_id,
                created_by=project.owner_id,
                name="Pipeline key",
                key_prefix="test",
                key_hash=uuid.uuid4().hex * 2,
                scopes=["read:pipelines"],
            )
            db_session.add(key)
            db_session.flush()
            key_id = key.id
        node = _persist_notification_run(db_session, project, config={})
        with owner_role(db_session):
            node.node_type, node.node_key = "ontology_query", "actions"
            run = db_session.get(ManagedPipelineRun, node.run_id)
            run.origin_api_key_ids = [str(key_id)]
            db_session.add_all([node, run])
            db_session.flush()
        args = dict(
            project=project,
            definition_node=ExecutionNode(
                node_key="actions",
                node_type="ontology_query",
                config={"record_kind": "actions", "action_status": action_status},
                dependencies=[],
                enabled=True,
            ),
            run_node=node,
            run_nodes={"actions": node},
            actor_id=project.owner_id,
            now=datetime.now(timezone.utc),
        )
        with pytest.raises(ManagedPipelineValidationError, match="API key"):
            ontology_operation_runtime.dispatch_ontology_operation_node(db_session, **args)
        with owner_role(db_session):
            key.scopes = ["read:pipelines", "read:entities"]
            key.project_ids = [str(uuid.uuid4())]
            db_session.add(key)
            db_session.flush()
        with pytest.raises(ManagedPipelineValidationError, match="API key"):
            ontology_operation_runtime.dispatch_ontology_operation_node(db_session, **args)
        with owner_role(db_session):
            key.project_ids = [str(project.id)]
            db_session.add(key)
            db_session.flush()
        ontology_operation_runtime.dispatch_ontology_operation_node(db_session, **args)
        asset = node.output_assets[0]
        if action_status == "failed":
            assert asset["rows"] == []
        with api_key_origin_scope([str(key_id)]):
            require_output_snapshot(db_session, node, asset, operation="read")
            with owner_role(db_session):
                db_session.execute(
                    text("UPDATE api_keys SET scopes='[\"read:pipelines\"]'::jsonb WHERE id=:id"),
                    {"id": key_id},
                )
            with pytest.raises(ManagedPipelineValidationError, match="API key"):
                require_output_snapshot(db_session, node, asset, operation="read")
        with pytest.raises(ManagedPipelineValidationError, match="API key"):
            require_output_snapshot(db_session, node, asset, operation="read")
        with owner_role(db_session):
            db_session.execute(
                text(
                    'UPDATE api_keys SET scopes=\'["read:pipelines","read:entities"]\'::jsonb '
                    "WHERE id=:id"
                ),
                {"id": key_id},
            )
        require_output_snapshot(db_session, node, asset, operation="read")
        with owner_role(db_session):
            db_session.execute(
                text("UPDATE users SET is_active=false WHERE id=:id"), {"id": project.owner_id}
            )
            from backend.modules.api_keys.merge_grant import keys_without_scope

            assert keys_without_scope(
                db_session, [key_id], "read:entities", project_id=project.id
            ) == [str(key_id)]
        with pytest.raises(ManagedPipelineValidationError, match="cannot read"):
            require_output_snapshot(db_session, node, asset, operation="read")
        with owner_role(db_session):
            db_session.execute(
                text("UPDATE users SET is_active=true WHERE id=:id"), {"id": project.owner_id}
            )
            other = User(
                tenant_id=project.tenant_id,
                email=f"other-{uuid.uuid4()}@example.test",
                display_name="Another person",
            )
            db_session.add(other)
            db_session.flush()
            successor = ApiKey(
                tenant_id=project.tenant_id,
                user_id=other.id,
                created_by=other.id,
                name="Other key",
                key_prefix="test",
                key_hash=uuid.uuid4().hex * 2,
                scopes=["read:entities"],
            )
            db_session.add(successor)
            db_session.flush()
            db_session.execute(
                text("UPDATE api_keys SET successor_id=:successor WHERE id=:id"),
                {"id": key_id, "successor": successor.id},
            )
        with pytest.raises(ManagedPipelineValidationError, match="API key"):
            require_output_snapshot(db_session, node, asset, operation="read")
