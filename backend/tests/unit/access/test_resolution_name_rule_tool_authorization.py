"""The name-rule agent tools gate on the capabilities a name rule actually uses.

Approving a name rule mints a new resolution-contract version and an alias
collapses several names into one entity on the next run, which is exactly what
``ontology.identity_resolution.configure`` names: "change how records are
matched into a single entity". The approval prompt is human consent, not
authorization, so without a gate the tools were reachable by any project member
with an agent.

Reading the report takes the two read-grade capabilities the payload touches,
``ontology.identity_resolution.read`` co-gated with ``ontology.data.read``,
following the co-gate on every payload-bearing resolution read.
"""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, col, select

from backend.core.agent.contracts import AgentInvocationContext
from backend.core.agent.resolution_name_rule_tools import (
    ApplyResolutionNameRulesTool,
    ResolutionNameRuleReportTool,
)
from backend.core.auth.base import AuthUser
from backend.models.access.users import User
from backend.models.communications.conversations import Conversation
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_NAME_RULE_SAME_ENTITY,
    EntityResolutionContract,
)
from backend.models.projects.projects import Project
from backend.models.workspaces.ontology import OntologyWorkspace
from backend.modules.ontology.identity_resolution.name_rules import stored_name_rules
from backend.modules.permissions import add_member, set_role
from backend.tests.support.acting_person import acting_as, join_organization

pytestmark = pytest.mark.unit

ETYPE = "organization"

#: The exact refusals the tools raise, so a gate that silently changed which
#: capability it names would fail here rather than pass on a looser substring.
_CONFIGURE_DENIED = "You do not have permission to apply resolution name rules in this project"
_READ_DENIED = "You do not have permission to read the resolution name-rule report"


def _auth(user: User) -> AuthUser:
    return AuthUser(
        user_id=str(user.id),
        email=user.email,
        display_name=user.display_name,
        is_admin=user.is_admin,
        tenant_id=user.tenant_id,
    )


def _fixture(db_session: Session, project: Project, actor: User) -> tuple[Entity, Conversation]:
    """The records an apply needs: a contract, a workspace, evidence, a chat."""

    db_session.add(
        EntityResolutionContract(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name=ETYPE,
            version=1,
            enabled=True,
        )
    )
    db_session.add(
        OntologyWorkspace(tenant_id=project.tenant_id, project_id=project.id, name="Ontology")
    )
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type=ETYPE,
        canonical_name="CIA",
        context_summary="CIA appears in cable traffic",
    )
    conversation = Conversation(
        tenant_id=project.tenant_id,
        project_id=project.id,
        user_id=actor.id,
        title="resolution prep",
    )
    db_session.add(entity)
    db_session.add(conversation)
    db_session.commit()
    db_session.refresh(entity)
    db_session.refresh(conversation)
    return entity, conversation


def _apply_tool(
    session_factory, project: Project, user: User, conversation: Conversation
) -> ApplyResolutionNameRulesTool:
    tool = ApplyResolutionNameRulesTool(
        session_factory,
        project.id,
        user_id=user.id,
        auth_user=_auth(user),
    )
    tool.set_invocation_context(
        AgentInvocationContext(
            conversation_id=conversation.id,
            model_id="test-model",
            tool_name=tool.name(),
            tool_call_id="call-1",
            turn_index=0,
            user_id=user.id,
        )
    )
    return tool


def _apply_input(entity: Entity) -> dict:
    return {
        "entity_type_name": ETYPE,
        "rules": [
            {
                "name": "CIA",
                "decision": RESOLUTION_NAME_RULE_SAME_ENTITY,
                "note": "one agency across the corpus",
                "aliases": ["Central Intelligence Agency"],
            }
        ],
        "source_refs": [{"kind": "entity", "id": str(entity.id)}],
    }


def _contract_versions(db_session: Session, project: Project) -> list[int]:
    db_session.expire_all()
    return sorted(
        row.version
        for row in db_session.exec(
            select(EntityResolutionContract).where(
                col(EntityResolutionContract.project_id) == project.id
            )
        ).all()
    )


def test_apply_refuses_a_member_and_admits_a_project_admin(
    db_session: Session,
    session_factory,
    project: Project,
    normal_user: User,
) -> None:
    """Configuring resolution is govern grade, so neither stored member role clears it.

    ``viewer`` is the storage role of every ordinary member, and ``editor`` is
    reachable through access-request approval; both hold read and write grade
    only. Only a project admin holds ``ontology.identity_resolution.configure``.
    """

    entity, conversation = _fixture(db_session, project, normal_user)
    add_member(db_session, project_id=project.id, user_id=normal_user.id, role="viewer")
    db_session.commit()
    tool = _apply_tool(session_factory, project, normal_user, conversation)

    with pytest.raises(ValueError, match=_CONFIGURE_DENIED):
        tool._execute_sync(_apply_input(entity))
    assert _contract_versions(db_session, project) == [1]

    set_role(db_session, project_id=project.id, user_id=normal_user.id, role="editor")
    db_session.commit()

    with pytest.raises(ValueError, match=_CONFIGURE_DENIED):
        tool._execute_sync(_apply_input(entity))
    assert _contract_versions(db_session, project) == [1]

    set_role(db_session, project_id=project.id, user_id=normal_user.id, role="admin")
    db_session.commit()

    result = tool._execute_sync(_apply_input(entity))

    assert "error" not in result, result
    assert result["applied_count"] == 1
    assert _contract_versions(db_session, project) == [1, 2]


def test_apply_refuses_a_non_member(
    db_session: Session,
    session_factory,
    project: Project,
    normal_user: User,
) -> None:
    entity, conversation = _fixture(db_session, project, normal_user)
    tool = _apply_tool(session_factory, project, normal_user, conversation)

    with pytest.raises(ValueError, match=_CONFIGURE_DENIED):
        tool._execute_sync(_apply_input(entity))
    assert _contract_versions(db_session, project) == [1]


def test_apply_refuses_a_tool_built_without_an_authenticated_user(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    """The AuthUser carries the tenant, so a bare user id is not authorization."""

    entity, conversation = _fixture(db_session, project, admin_user)
    tool = ApplyResolutionNameRulesTool(session_factory, project.id, user_id=admin_user.id)
    tool.set_invocation_context(
        AgentInvocationContext(
            conversation_id=conversation.id,
            model_id="test-model",
            tool_name=tool.name(),
            tool_call_id="call-1",
            turn_index=0,
            user_id=admin_user.id,
        )
    )

    with pytest.raises(ValueError, match="authenticated user context is required"):
        tool._execute_sync(_apply_input(entity))
    assert _contract_versions(db_session, project) == [1]


def test_report_refuses_a_non_member_and_admits_a_viewer(
    db_session: Session,
    session_factory,
    project: Project,
    normal_user: User,
) -> None:
    _fixture(db_session, project, normal_user)
    tool = ResolutionNameRuleReportTool(session_factory, project.id, auth_user=_auth(normal_user))

    with pytest.raises(ValueError, match=_READ_DENIED):
        tool._execute_sync({"entity_type_name": ETYPE})

    join_organization(db_session, normal_user, project.tenant_id)
    add_member(db_session, project_id=project.id, user_id=normal_user.id, role="viewer")
    db_session.commit()

    with acting_as(normal_user, project.tenant_id):
        report = tool._execute_sync({"entity_type_name": ETYPE})

    assert report["entity_type_name"] == ETYPE
    assert report["contract_version"] == 1


def test_a_permitted_apply_still_records_the_rule_it_approved(
    db_session: Session,
    session_factory,
    project: Project,
    normal_user: User,
) -> None:
    """The gate must not change what a permitted call writes."""

    entity, conversation = _fixture(db_session, project, normal_user)
    add_member(db_session, project_id=project.id, user_id=normal_user.id, role="admin")
    db_session.commit()
    tool = _apply_tool(session_factory, project, normal_user, conversation)

    result = tool._execute_sync(_apply_input(entity))

    assert result["contract_version"] == 2
    contract = db_session.exec(
        select(EntityResolutionContract)
        .where(col(EntityResolutionContract.project_id) == project.id)
        .where(col(EntityResolutionContract.version) == 2)
    ).one()
    stored = stored_name_rules(contract)
    assert [entry["normalized_name"] for entry in stored] == ["cia"]
    assert stored[0]["aliases"] == ["central intelligence agency"]
    assert stored[0]["approved_by"] == str(normal_user.id)
    assert uuid.UUID(str(normal_user.id))
