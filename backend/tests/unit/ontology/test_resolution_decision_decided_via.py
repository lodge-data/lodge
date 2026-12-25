"""A review decision records the agent that made it for a person."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.api.admin_entity.resolution import decided_via_key_name
from backend.core.auth.base import AuthUser
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_PROPOSED,
    EntityResolutionDecision,
)
from backend.models.projects.projects import Project
from backend.modules.api_keys.service_lifecycle import issue_api_key
from backend.modules.ontology.resolution.decisions import accept_decision, reject_decision

pytestmark = pytest.mark.unit


def _decision(db_session: Session, project: Project) -> tuple[EntityResolutionDecision, Entity]:
    entities = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="person",
            canonical_name=name,
            aliases=[],
            properties={},
            mention_count=1,
        )
        for name in ("Isaiah Brennick", "Zay Brennick")
    ]
    db_session.add_all(entities)
    db_session.flush()
    decision = EntityResolutionDecision(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="person",
        pair_key=":".join(sorted(str(entity.id) for entity in entities)),
        source_entity_id=entities[0].id,
        candidate_entity_id=entities[1].id,
        status=RESOLUTION_DECISION_PROPOSED,
        source_kind="probabilistic",
        evidence_label="name_similarity",
        evidence_value="nickname",
    )
    db_session.add(decision)
    db_session.flush()
    return decision, entities[0]


def _caller(
    user: User, *, api_key_id: uuid.UUID | None, api_key_name: str | None = None
) -> AuthUser:
    return AuthUser(
        user_id=str(user.id),
        email=user.email,
        display_name=user.email,
        tenant_id=user.tenant_id,
        api_key_id=api_key_id,
        api_key_name=api_key_name,
    )


def test_an_agent_key_names_the_agent(db_session: Session, admin_user: User) -> None:
    issued = issue_api_key(
        db_session,
        name="MCP: Claude",
        created_by=admin_user.id,
        user_id=admin_user.id,
        tenant_id=admin_user.tenant_id,
        scopes=[],
    )

    caller = _caller(admin_user, api_key_id=issued.id, api_key_name="MCP: Claude")

    assert decided_via_key_name(caller) == "MCP: Claude"


def test_a_browser_session_names_no_agent(admin_user: User) -> None:
    assert decided_via_key_name(_caller(admin_user, api_key_id=None)) is None


def test_reject_records_the_agent_beside_the_person(
    db_session: Session, project: Project, admin_user: User
) -> None:
    decision, _keeper = _decision(db_session, project)

    row = reject_decision(
        db_session,
        decision_id=decision.id,
        tenant_id=project.tenant_id,
        actor_id=admin_user.id,
        note="different sport in the travel roster",
        decided_via="MCP: Claude",
    )

    assert row.decided_by == admin_user.id
    assert row.decided_via == "MCP: Claude"


def test_accept_records_the_agent_beside_the_person(
    db_session: Session, project: Project, admin_user: User
) -> None:
    decision, keeper = _decision(db_session, project)

    result = accept_decision(
        db_session,
        decision_id=decision.id,
        tenant_id=project.tenant_id,
        keeper_entity_id=keeper.id,
        actor_id=admin_user.id,
        note="same student ID in compliance",
        decided_via="MCP: Claude",
    )

    assert result.decision.decided_by == admin_user.id
    assert result.decision.decided_via == "MCP: Claude"
