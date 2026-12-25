"""Reconfiguring a contract must not destroy its approved name rules.

Observed on a live agent run: the agent ruled eight names across two
entity types, then called configure_resolution once to adjust a strategy.
Both supersede paths built the successor contract from a hand-listed set
of columns that did not include ``name_rules``, so every rule was wiped
in the same millisecond the new version was written. The report then
read ``rules=0`` and the adjudicator got the whole quadratic workload
back.

Name rules are approved through their own review lane, so no caller of
these paths is holding them. Carry-forward is therefore the only safe
default, and clearing has to be explicit.
"""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, col, select

from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.contract_admin import (
    create_resolution_contract,
)
from backend.modules.ontology.identity_resolution.name_rules import apply_name_rules

ENTITY_TYPE = "organization"


def _active_rules(session: Session, project_id: uuid.UUID) -> list[dict]:
    """Read the stored rules straight from the table.

    Deliberately not routed through the carry-forward helper: a test that
    observes the fix through code the fix introduced cannot fail on the
    pre-fix tree, it can only fail to import.
    """

    contract = session.exec(
        select(EntityResolutionContract)
        .where(col(EntityResolutionContract.project_id) == project_id)
        .where(col(EntityResolutionContract.entity_type_name) == ENTITY_TYPE)
        .where(col(EntityResolutionContract.enabled).is_(True))
        .order_by(col(EntityResolutionContract.version).desc())
    ).first()
    return [r for r in (contract.name_rules if contract else None) or [] if isinstance(r, dict)]


def _rule_names(session: Session, project_id: uuid.UUID) -> set[str]:
    return {str(rule.get("normalized_name")) for rule in _active_rules(session, project_id)}


def _seed_contract(session: Session, project_id: uuid.UUID) -> None:
    create_resolution_contract(
        session,
        tenant_id=None,
        project_id=project_id,
        entity_type_name=ENTITY_TYPE,
        strategy="disabled",
    )
    session.commit()


def _approve_two_rules(session: Session, project_id: uuid.UUID) -> None:
    apply_name_rules(
        session,
        tenant_id=None,
        project_id=project_id,
        entity_type_name=ENTITY_TYPE,
        changes=[
            {
                "name": "CIA",
                "decision": "same_entity",
                "note": "one agency in this corpus",
                "aliases": ["Central Intelligence Agency"],
            },
            {
                "name": "Headquarters",
                "decision": "adjudicate",
                "note": "denotes a different org per document",
            },
        ],
        approved_via="agent",
    )
    session.commit()


def test_reconfiguring_keeps_approved_rules(db_session: Session, project: Project) -> None:
    """The exact live failure: rule, then reconfigure, and rules survive."""

    project_id = project.id
    _seed_contract(db_session, project_id)
    _approve_two_rules(db_session, project_id)
    assert _rule_names(db_session, project_id) == {"cia", "headquarters"}

    create_resolution_contract(
        db_session,
        tenant_id=None,
        project_id=project_id,
        entity_type_name=ENTITY_TYPE,
        strategy="disabled",
    )
    db_session.commit()

    assert _rule_names(db_session, project_id) == {"cia", "headquarters"}


def test_aliases_survive_reconfiguring(db_session: Session, project: Project) -> None:
    """An alias is the part that spans names; losing it splits the entity."""

    project_id = project.id
    _seed_contract(db_session, project_id)
    _approve_two_rules(db_session, project_id)

    create_resolution_contract(
        db_session,
        tenant_id=None,
        project_id=project_id,
        entity_type_name=ENTITY_TYPE,
        strategy="disabled",
    )
    db_session.commit()

    carried = _active_rules(db_session, project_id)
    cia = next(rule for rule in carried if rule["normalized_name"] == "cia")
    assert cia["aliases"] == ["central intelligence agency"]
    assert cia["decision"] == "same_entity"


def test_rules_can_still_be_cleared_explicitly(db_session: Session, project: Project) -> None:
    """Carry-forward is a default, not a one-way door."""

    project_id = project.id
    _seed_contract(db_session, project_id)
    _approve_two_rules(db_session, project_id)

    create_resolution_contract(
        db_session,
        tenant_id=None,
        project_id=project_id,
        entity_type_name=ENTITY_TYPE,
        strategy="disabled",
        name_rules=[],
    )
    db_session.commit()

    assert _rule_names(db_session, project_id) == set()


def test_an_unbounded_alias_list_is_refused(db_session: Session, project: Project) -> None:
    """One rule is one merge instruction; its width has to be bounded too.

    The per-call cap bounds how many RULES arrive, not how many names any one
    of them sweeps into a single entity, and the list is copied forward into
    every later contract version.
    """

    from backend.modules.ontology.identity_resolution.name_rules.name_rule_store import (
        MAX_ALIASES_PER_RULE,
        InvalidNameRuleError,
    )

    project_id = project.id
    _seed_contract(db_session, project_id)

    with pytest.raises(InvalidNameRuleError) as refused:
        apply_name_rules(
            db_session,
            tenant_id=None,
            project_id=project_id,
            entity_type_name=ENTITY_TYPE,
            changes=[
                {
                    "name": "CIA",
                    "decision": "same_entity",
                    "aliases": [f"Front Company {index}" for index in range(51)],
                }
            ],
            approved_via="agent",
        )
    assert str(MAX_ALIASES_PER_RULE) in str(refused.value)
    db_session.rollback()
    assert _rule_names(db_session, project_id) == set()

    apply_name_rules(
        db_session,
        tenant_id=None,
        project_id=project_id,
        entity_type_name=ENTITY_TYPE,
        changes=[
            {
                "name": "CIA",
                "decision": "same_entity",
                "aliases": [f"Front Company {index}" for index in range(MAX_ALIASES_PER_RULE)],
            }
        ],
        approved_via="agent",
    )
    db_session.commit()
    assert _rule_names(db_session, project_id) == {"cia"}


def test_a_fresh_contract_starts_with_no_rules(db_session: Session, project: Project) -> None:
    """Carry-forward must not invent rules where none were approved."""

    project_id = project.id
    _seed_contract(db_session, project_id)
    assert _rule_names(db_session, project_id) == set()
