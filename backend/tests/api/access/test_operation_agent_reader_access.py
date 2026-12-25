"""A queued operation restores current authority before disclosing its target to a model."""

from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import text

from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.modules.ontology.operations import create_operation_run, execute_operation_run
from backend.modules.ontology.operations.agent_invocation import invoke_agent_task_for_operation
from backend.modules.ontology.operations.errors import (
    OperationPolicyError,
    OperationValidationError,
)
from backend.tests.api.agent.test_agent_run_document_read_lineage import (
    agent_run_with_reads as agent_run_with_reads,
)
from backend.tests.support.database_roles import owner_role
from backend.tests.support.guest_access import define_dimension, restrict_entity, restrict_operation

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("changed", ["read", "agent", "inactive", "other_tenant"])
def test_invocation_checks_current_authorizer_before_the_model_starts(
    db_session, project, admin_user, agent_run_with_reads, provisioned_tenant, monkeypatch, changed
):
    case = agent_run_with_reads
    assert case.seen["calls"] == 1
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(admin_user.id))),
    ):
        operation = db_session.get(OntologyOperationTypeDefinition, case.run.operation_type_id)
        target = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="receipt",
            canonical_name="Queued private receipt",
        )
        db_session.add(target)
        db_session.flush()
        run = create_operation_run(
            db_session,
            operation_type=operation,
            target_entity=target,
            actor_id=admin_user.id,
            caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
        )
        execute_operation_run(
            db_session,
            run=run,
            actor_id=admin_user.id,
            caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
        )
        db_session.commit()
        run_id, target_id = run.id, target.id
        if changed in {"read", "agent"}:
            keys = define_dimension(db_session, project, "queued_agent_reader", ["approved"])
            if changed == "read":
                restrict_entity(db_session, keys, target_id, "approved")
            else:
                restrict_operation(db_session, keys, "entity", target_id, "agent", "approved")
        else:
            with owner_role(db_session):
                if changed == "inactive":
                    db_session.execute(
                        text("UPDATE users SET is_active=false WHERE id=:id"),
                        {"id": admin_user.id},
                    )
                else:
                    db_session.execute(
                        text("UPDATE users SET tenant_id=:tenant WHERE id=:id"),
                        {"id": admin_user.id, "tenant": provisioned_tenant.id},
                    )
        db_session.commit()
    with owner_role(db_session):
        current = db_session.get(OntologyOperationRun, run_id, populate_existing=True)
        operation = db_session.get(
            OntologyOperationTypeDefinition, current.operation_type_id, populate_existing=True
        )
    with pytest.raises((OperationPolicyError, OperationValidationError, HTTPException)):
        invoke_agent_task_for_operation(
            db_session, run=current, operation_type=operation, sink=SimpleNamespace()
        )
    assert case.seen["calls"] == 1


def test_invocation_uses_the_approver_instead_of_the_ambient_executor(
    db_session, project, admin_user, normal_user, monkeypatch
):
    from backend.core.middleware.principal_context import get_access_principal
    from backend.core.middleware.tenant_context import get_tenant_id
    from backend.modules.ontology.operations import agent_invocation
    from backend.tests.support.asset_sharing_api import member

    member(db_session, project, normal_user, role="editor")
    run = SimpleNamespace(
        project_id=project.id,
        tenant_id=project.tenant_id,
        approved_by=normal_user.id,
        executed_by=admin_user.id,
        proposed_by=admin_user.id,
    )
    monkeypatch.setattr(
        agent_invocation,
        "_invoke_agent_task_for_operation",
        lambda *args, **kwargs: (get_access_principal(), get_tenant_id()),
    )
    executor = AccessPrincipal("user", str(admin_user.id))
    with tenant_scope(project.tenant_id), principal_scope(executor):
        principal, tenant = invoke_agent_task_for_operation(
            db_session, run=run, operation_type=SimpleNamespace(), sink=SimpleNamespace()
        )
        assert principal == AccessPrincipal("user", str(normal_user.id))
        assert tenant == project.tenant_id
        assert get_access_principal() == executor
