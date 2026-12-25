"""Entity merges preserve protected values and each source's independent requirement."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.entity_survivors import survivor_ids
from backend.modules.ontology.record_rendering import render_entity
from backend.modules.ontology.resolution.manual_merge_batch import merge_entity_batch
from backend.modules.permissions.data_access.property_values import (
    set_rule_properties,
    withdraw_rule_properties,
)
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.integration.access.test_operation_runs_access import _as
from backend.tests.integration.access.test_operation_runs_access import member as member
from backend.tests.support.guest_access import define_dimension, grant_principal, owner_role

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def _entity(session: Session, project: Project, name: str, properties: dict) -> Entity:
    row = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name=name,
        properties=properties,
    )
    session.add(row)
    session.flush()
    return row


def _merge_protected_pair(db_session: Session, project: Project, actor: User):
    """Merge a victim carrying a protected ssn into a keeper carrying a protected nickname."""
    keeper = _entity(db_session, project, "Keeper", {"nickname": "Kes"})
    victim = _entity(db_session, project, "Victim", {"ssn": "555-01-0001"})
    keeper_id, victim_id = keeper.id, victim.id
    keys = define_dimension(db_session, project, "merge", ["pii", "internal"])
    source_rule, keeper_rule = uuid.uuid4(), uuid.uuid4()
    with owner_role(db_session):
        for entity, name, key, rule in (
            (victim, "ssn", "pii", source_rule),
            (keeper, "nickname", "internal", keeper_rule),
        ):
            set_rule_properties(
                db_session,
                project.id,
                AssetKind.ENTITY,
                entity.id,
                rule,
                {
                    name: AccessRequirements(
                        frozenset({ScopeRequirement(keys.dimension, frozenset({keys.keys[key]}))})
                    )
                },
            )
    db_session.expire_all()
    with _as(project, actor):
        merge_entity_batch(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            keeper_entity_id=keeper_id,
            duplicate_entity_ids=[victim_id],
            actor_id=None,
            canonical_name=None,
            note="same person",
        )
    db_session.expire_all()
    return keeper_id, victim_id, keys, source_rule, keeper_rule


def test_victim_protected_value_shows_on_the_keeper_without_disclosing_or_declassifying_it(
    db_session: Session, project: Project, member: User
) -> None:
    keeper_id, victim_id, keys, source_rule, keeper_rule = _merge_protected_pair(
        db_session, project, member
    )
    with _as(project, member) as principal:
        # The duplicate stays, archived behind the keeper, and keeps its value.
        retired = db_session.get(Entity, victim_id)
        assert retired is not None and retired.archived_at is not None
        assert survivor_ids(db_session, project_id=project.id, entity_ids=[victim_id]) == {
            victim_id: keeper_id
        }
        merged = db_session.get(Entity, keeper_id)
        assert merged is not None
        row = render_entity(db_session, merged)
        assert "ssn" not in row["properties"] and "nickname" not in row["properties"]
        grant_principal(db_session, keys, principal, "pii", "internal")
        row = render_entity(db_session, merged)
        assert row["properties"]["ssn"] == "555-01-0001"
        assert row["properties"]["nickname"] == "Kes"
    with owner_role(db_session):
        sources = db_session.execute(
            text(
                "SELECT target_id,property_name,rule_id "
                "FROM lodge_private.property_rule_contributions "
                "WHERE project_id=:project AND target_id IN (:keeper,:victim)"
            ),
            {"project": project.id, "keeper": keeper_id, "victim": victim_id},
        ).all()
    # Each source keeps its own independent requirement on the entity that
    # carries the value; nothing was rewritten onto the keeper.
    assert {(target, name, rule) for target, name, rule in sources} == {
        (victim_id, "ssn", source_rule),
        (keeper_id, "nickname", keeper_rule),
    }


def test_withdrawing_the_source_rule_after_a_merge_does_not_lose_the_value_from_the_keeper(
    db_session: Session, project: Project, member: User
) -> None:
    keeper_id, victim_id, keys, source_rule, keeper_rule = _merge_protected_pair(
        db_session, project, member
    )
    with owner_role(db_session):
        withdraw_rule_properties(db_session, project.id, source_rule)
        remaining = db_session.execute(
            text(
                "SELECT property_name,rule_id FROM lodge_private.property_rule_contributions "
                "WHERE project_id=:project AND target_id IN (:keeper,:victim)"
            ),
            {"project": project.id, "keeper": keeper_id, "victim": victim_id},
        ).all()
    assert remaining == [("nickname", keeper_rule)]
    db_session.expire_all()
    with _as(project, member) as principal:
        grant_principal(db_session, keys, principal, "pii", "internal")
        merged = db_session.get(Entity, keeper_id)
        assert merged is not None
        assert render_entity(db_session, merged)["properties"]["ssn"] == "555-01-0001"
