"""Protected values are absent until the acting principal holds every requirement."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.knowledge.entities import EntityRelationship
from backend.models.projects.projects import Project
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.record_rendering import render_entity, render_relationship
from backend.modules.permissions.data_access.property_values import set_rule_properties
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.integration.access.test_operation_runs_access import _as, _protect_property
from backend.tests.integration.access.test_operation_runs_access import member as member
from backend.tests.support.guest_access import define_dimension, grant_principal, owner_role
from backend.tests.unit.access.test_marking_write_protection import _entity

pytestmark = pytest.mark.unit


@pytest.mark.parametrize("value", ["123-45-6789", {"redacted": True, "value": "real"}, [1, 2, 3]])
def test_protected_property_is_omitted_without_a_sentinel_or_data_loss(
    db_session: Session, project: Project, member: User, value: object
) -> None:
    entity = _entity(db_session, project, ssn=value, city="Madison")
    keys = define_dimension(db_session, project, "identity", ["staff", "auditor"])
    _protect_property(db_session, keys, entity, "ssn", "staff")
    _protect_property(db_session, keys, entity, "ssn", "auditor")
    db_session.expire(entity)
    with _as(project, member) as principal:
        assert render_entity(db_session, entity)["properties"] == {"city": "Madison"}
        grant_principal(db_session, keys, principal, "staff")
        assert "ssn" not in render_entity(db_session, entity)["properties"]
        grant_principal(db_session, keys, principal, "auditor")
        assert render_entity(db_session, entity)["properties"]["ssn"] == value


def test_relationship_and_entity_values_have_independent_requirements(
    db_session: Session, project: Project, member: User
) -> None:
    source = _entity(db_session, project, salary=10)
    target = _entity(db_session, project, city="Verona")
    edge = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=source.id,
        to_entity_id=target.id,
        relationship_type="knows",
        properties={"salary": 20, "since": 2020},
    )
    db_session.add(edge)
    db_session.flush()
    keys = define_dimension(db_session, project, "relationship", ["staff"])
    requirement = AccessRequirements(
        frozenset({ScopeRequirement(keys.dimension, frozenset({keys.keys["staff"]}))})
    )
    with owner_role(db_session):
        set_rule_properties(
            db_session,
            project.id,
            AssetKind.RELATIONSHIP,
            edge.id,
            uuid.uuid4(),
            {"salary": requirement},
        )
    db_session.expire(edge)
    with _as(project, member) as principal:
        assert render_entity(db_session, source)["properties"] == {"salary": 10}
        assert render_relationship(db_session, edge)["properties"] == {"since": 2020}
        grant_principal(db_session, keys, principal, "staff")
        assert render_relationship(db_session, edge)["properties"]["salary"] == 20
