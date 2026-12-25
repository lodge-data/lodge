"""A branch pipeline save resolves its connection without widening access."""

import uuid
from types import SimpleNamespace

import pytest
from sqlmodel import Session

from backend.core.connectors.security.crypto import encrypt_credentials
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.connectors.accounts import ConnectorAccount
from backend.models.connectors.configs import ConnectorConfig
from backend.models.pipelines import (
    ManagedPipelineDefinitionCreate,
    ManagedPipelineDefinitionUpdate,
    ManagedPipelineNodeSpec,
)
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines import create_pipeline_definition, update_pipeline_definition
from backend.modules.managed_pipelines.definitions.connection_access import (
    require_owner_can_use_connections,
    require_personal_logins_changed_by_owner,
)
from backend.modules.managed_pipelines.errors import (
    ManagedPipelinePermissionError,
    ManagedPipelineValidationError,
)
from backend.tests.support.branch_worker import branch_worker_scope
from backend.tests.support.pipeline_actors import pipeline_actor_scope as pipeline_actor_scope
from backend.workers.connectors.branch_state import writable_connector

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("pipeline_actor_scope")]


def test_pipeline_save_uses_branch_connection_and_preserves_personal_account_rules(
    db_session: Session, project, admin_user, normal_user
):
    project_id, tenant_id, actor_id, other_id = (
        project.id, project.tenant_id, admin_user.id, normal_user.id
    )
    account = ConnectorAccount(
        tenant_id=tenant_id, owner_user_id=actor_id, connector_type="github",
        display_name="Personal account", audience="personal", allowed_actions=["read"],
        credentials_encrypted=encrypt_credentials({"personal_access_token": "test-only-token"}),
        resource_config={},
    )
    db_session.add(account)
    db_session.flush()
    connector = ConnectorConfig(
        tenant_id=tenant_id, project_id=project_id, connector_type="github",
        display_name="Connection", account_id=account.id, credentials_encrypted="",
    )
    db_session.add(connector)
    db_session.flush()
    logical_id = connector.id
    inherited = ConnectorConfig(
        tenant_id=tenant_id, project_id=project_id, connector_type="github",
        display_name="Inherited connection", account_id=account.id, credentials_encrypted="",
    )
    db_session.add(inherited)
    db_session.flush()
    node = ManagedPipelineNodeSpec(
        node_key="source", node_type="connector_sync",
        config={"connector_id": str(logical_id), "dispatch_mode": "pipeline"},
    )
    inherited_node = ManagedPipelineNodeSpec(
        node_key="inherited", node_type="connector_sync",
        config={"connector_id": str(inherited.id), "dispatch_mode": "pipeline"},
    )
    definition = create_pipeline_definition(
        db_session, project=project, actor_id=actor_id,
        body=ManagedPipelineDefinitionCreate(
            project_id=project_id, name="Test", nodes=[node, inherited_node]
        ),
    )
    definition_id = definition.id
    branch = ProjectBranch(project_id=project_id, tenant_id=tenant_id, name="Draft")
    sibling = ProjectBranch(project_id=project_id, tenant_id=tenant_id, name="Sibling")
    db_session.add_all([branch, sibling])
    db_session.commit()
    branch_id, sibling_id = branch.id, sibling.id
    with selected_branch_scope(branch_id), branch_worker_scope(db_session):
        working = writable_connector(db_session, logical_id)
        assert working.id != logical_id
        working_id = working.id
        db_session.commit()
    db_session.expunge_all()
    with selected_branch_scope(branch_id):
        current_project = db_session.get(Project, project_id)
        updated = update_pipeline_definition(
            db_session, project=current_project, definition_id=definition_id, actor_id=actor_id,
            body=ManagedPipelineDefinitionUpdate(nodes=[node, inherited_node]),
        )
        assert updated.project_branch_id == branch_id
        physical_node = ManagedPipelineNodeSpec(
            node_key="physical", node_type="connector_sync",
            config={"connector_id": str(working_id), "dispatch_mode": "pipeline"},
        )
        require_owner_can_use_connections(
            db_session, project=current_project, nodes=[node, inherited_node, physical_node],
            owner_id=actor_id,
        )
        with pytest.raises(ManagedPipelinePermissionError):
            require_owner_can_use_connections(
                db_session, project=current_project, nodes=[node], owner_id=other_id,
            )
        with pytest.raises(ManagedPipelinePermissionError):
            require_personal_logins_changed_by_owner(
                db_session, project=current_project, nodes=[node], changed_by=other_id,
            )
        with pytest.raises(ManagedPipelineValidationError):
            require_owner_can_use_connections(
                db_session, project=SimpleNamespace(id=uuid.uuid4(), tenant_id=tenant_id),
                nodes=[node], owner_id=actor_id,
            )
        with pytest.raises(ManagedPipelineValidationError):
            require_owner_can_use_connections(
                db_session, project=SimpleNamespace(id=project_id, tenant_id=uuid.uuid4()),
                nodes=[node], owner_id=actor_id,
            )
    with selected_branch_scope(sibling_id):
        db_session.expunge_all()
        current_project = db_session.get(Project, project_id)
        with pytest.raises(ManagedPipelineValidationError):
            require_owner_can_use_connections(
                db_session, project=current_project, nodes=[physical_node], owner_id=actor_id,
            )
