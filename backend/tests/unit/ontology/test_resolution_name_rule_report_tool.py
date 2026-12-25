"""The agent's name-rule report must describe the contract the way the API does.

``name_rules_for`` is keyed by every name a rule covers, so an alias rule appears
under its own name AND under each alias. Listing that mapping's values reported
one alias rule as two or three separate rules, and the agent reads this report to
decide what still needs ruling.
"""

from __future__ import annotations

import pytest
from sqlmodel import Session

from backend.core.agent.resolution_name_rule_tools import ResolutionNameRuleReportTool
from backend.core.auth.base import AuthUser
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_NAME_RULE_SAME_ENTITY,
    EntityResolutionContract,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.name_rules import (
    active_contract,
    apply_name_rules,
    name_rules_for,
    stored_name_rules,
)
from backend.modules.permissions import add_member

pytestmark = [pytest.mark.unit, pytest.mark.usefixtures("acting_admin")]

ETYPE = "organization"


def _auth(user: User) -> AuthUser:
    return AuthUser(
        user_id=str(user.id),
        email=user.email,
        display_name=user.display_name,
        is_admin=user.is_admin,
        tenant_id=user.tenant_id,
    )


def _entities(db_session: Session, project: Project, name: str, count: int) -> None:
    db_session.add_all(
        [
            Entity(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type=ETYPE,
                canonical_name=name,
                context_summary=f"{name} mention {index}",
            )
            for index in range(count)
        ]
    )


def _alias_rule(db_session: Session, project: Project) -> None:
    """One rule covering three names, which is where the duplication came from."""

    db_session.add(
        EntityResolutionContract(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name=ETYPE,
            version=1,
            enabled=True,
        )
    )
    db_session.commit()
    apply_name_rules(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=ETYPE,
        changes=[
            {
                "name": "CIA",
                "decision": RESOLUTION_NAME_RULE_SAME_ENTITY,
                "note": "one agency across the corpus",
                "aliases": ["Central Intelligence Agency", "KUBARK"],
            }
        ],
    )
    db_session.commit()


def test_an_alias_rule_is_reported_once_not_once_per_covered_name(
    db_session: Session,
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    _entities(db_session, project, "CIA", 2)
    _entities(db_session, project, "Central Intelligence Agency", 2)
    _entities(db_session, project, "KUBARK", 2)
    db_session.commit()
    _alias_rule(db_session, project)
    add_member(db_session, project_id=project.id, user_id=admin_user.id, role="viewer")
    db_session.commit()

    report = ResolutionNameRuleReportTool(
        session_factory, project.id, auth_user=_auth(admin_user)
    )._execute_sync({"entity_type_name": ETYPE})

    contract = active_contract(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name=ETYPE,
    )
    # The keyed lookup covers three names; the rule list is still one rule.
    assert sorted(name_rules_for(contract)) == [
        "central intelligence agency",
        "cia",
        "kubark",
    ]
    assert len(report["existing_rules"]) == 1
    assert report["existing_rules"][0]["normalized_name"] == "cia"
    assert report["existing_rules"][0]["aliases"] == ["central intelligence agency", "kubark"]
    # The agent and a REST client must read the same contract the same way:
    # ``stored_name_rules`` is what the HTTP report returns.
    assert report["existing_rules"] == stored_name_rules(contract)
    assert report["contract_version"] == contract.version
