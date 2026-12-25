"""The shared ontology readers enforce canonical access, before pagination.

Reads rely on row-level security; non-read operations (and ``embed`` under a
public disclosure) exclude refused records, properties and summaries inside the
same statements and renderers every entity surface uses.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import or_, select
from sqlmodel import Session, col

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_property_definitions import OntologyPropertyDefinition
from backend.models.projects.projects import Project
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.entity_ordering import parse_entity_order
from backend.modules.ontology.entity_visibility import entity_visibility
from backend.modules.ontology.property_filters import (
    PropertyFilter,
    build_property_filter_clause,
)
from backend.modules.ontology.property_values.service import sync_entity_property_values
from backend.modules.ontology.read_model_entities import active_entity_counts_by_type
from backend.modules.ontology.record_rendering import render_entities
from backend.modules.permissions import add_member
from backend.modules.permissions.data_access.property_values import set_rule_properties
from backend.modules.permissions.disclosure import public_disclosure
from backend.tests.support.acting_person import join_organization
from backend.tests.support.guest_access import (
    _requirement,
    define_dimension,
    grant_principal,
    owner_role,
    restrict_entity,
    restrict_operation,
)

pytestmark = pytest.mark.integration


def _entity(session: Session, project: Project, name: str, **properties: object) -> Entity:
    entity = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="Athlete",
        canonical_name=name,
        context_summary=f"{name} summary",
        properties={"team": "red", **properties},
    )
    session.add(entity)
    session.flush()
    sync_entity_property_values(session, entity)
    session.flush()
    return entity


def _define(session: Session, project: Project, *names: str) -> None:
    for name in names:
        session.add(
            OntologyPropertyDefinition(
                tenant_id=project.tenant_id, project_id=project.id, name=name, value_type="string"
            )
        )
    session.flush()


def _member(session: Session, project: Project, user: User) -> AccessPrincipal:
    join_organization(session, user, project.tenant_id)
    add_member(session, project_id=project.id, user_id=user.id, role="viewer")
    session.commit()
    return AccessPrincipal("user", str(user.id))


def _page(session: Session, project: Project, operation: str = "read") -> list[uuid.UUID]:
    visibility = entity_visibility(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="Athlete",
        operation=operation,  # type: ignore[arg-type]
    )
    order = parse_entity_order("name:asc", definitions_by_name={})
    return [row.entity_id for row in visibility.page(order=order, limit=50)]


def _count(session: Session, project: Project, operation: str = "read") -> int:
    return entity_visibility(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="Athlete",
        operation=operation,  # type: ignore[arg-type]
    ).count()


def test_record_restriction_hides_the_record_until_the_caller_is_entitled(
    db_session: Session, project: Project, normal_user: User
) -> None:
    open_record = _entity(db_session, project, "A open")
    restricted = _entity(db_session, project, "B restricted")
    defined = define_dimension(db_session, project, "team", ["staff"])
    restrict_entity(db_session, defined, restricted.id, "staff")
    reader = _member(db_session, project, normal_user)

    with tenant_scope(project.tenant_id), principal_scope(reader):
        assert _page(db_session, project) == [open_record.id]
        assert _count(db_session, project) == 1
        assert active_entity_counts_by_type(
            db_session, project_id=project.id, tenant_id=project.tenant_id
        ) == {"Athlete": 1}

    grant_principal(db_session, defined, reader, "staff")
    with tenant_scope(project.tenant_id), principal_scope(reader):
        assert _page(db_session, project) == [open_record.id, restricted.id]
        assert _count(db_session, project) == 2


def test_operation_only_restriction_excludes_before_pagination_but_not_from_reads(
    db_session: Session, project: Project, normal_user: User
) -> None:
    open_record = _entity(db_session, project, "A open")
    agent_refused = _entity(db_session, project, "B agent refused")
    defined = define_dimension(db_session, project, "release", ["agents"])
    restrict_operation(db_session, defined, "entity", agent_refused.id, "agent", "agents")
    restrict_operation(db_session, defined, "entity", agent_refused.id, "aggregate", "agents")
    reader = _member(db_session, project, normal_user)

    with tenant_scope(project.tenant_id), principal_scope(reader):
        assert _page(db_session, project) == [open_record.id, agent_refused.id]
        assert _page(db_session, project, "agent") == [open_record.id]
        assert _count(db_session, project, "agent") == 1
        assert active_entity_counts_by_type(
            db_session, project_id=project.id, tenant_id=project.tenant_id
        ) == {"Athlete": 1}

    grant_principal(db_session, defined, reader, "agents")
    with tenant_scope(project.tenant_id), principal_scope(reader):
        assert _page(db_session, project, "agent") == [open_record.id, agent_refused.id]
        assert active_entity_counts_by_type(
            db_session, project_id=project.id, tenant_id=project.tenant_id
        ) == {"Athlete": 2}


def test_embed_only_restriction_hides_the_record_in_a_public_read_only(
    db_session: Session, project: Project, normal_user: User
) -> None:
    open_record = _entity(db_session, project, "A open")
    not_public = _entity(db_session, project, "B not public")
    defined = define_dimension(db_session, project, "release", ["public"])
    restrict_operation(db_session, defined, "entity", not_public.id, "embed", "public")
    reader = _member(db_session, project, normal_user)

    with tenant_scope(project.tenant_id), principal_scope(reader):
        assert _page(db_session, project) == [open_record.id, not_public.id]
        with public_disclosure():
            assert _page(db_session, project) == [open_record.id]
            assert _count(db_session, project) == 1


def test_property_filters_in_separate_groups_gate_their_own_property(
    db_session: Session, project: Project, normal_user: User
) -> None:
    _define(db_session, project, "salary", "grade")
    salary_refused = _entity(db_session, project, "A salary refused", salary="high", grade="b")
    grade_refused = _entity(db_session, project, "B grade refused", salary="low", grade="a")
    defined = define_dimension(db_session, project, "release", ["export"])
    for entity, name in ((salary_refused, "salary"), (grade_refused, "grade")):
        restrict_operation(
            db_session, defined, "entity", entity.id, "export", "export", property_name=name
        )
    reader = _member(db_session, project, normal_user)

    def matching(operation: str) -> set[uuid.UUID]:
        groups = [
            build_property_filter_clause(
                [PropertyFilter(key=key, op="eq", values=[value])],
                target="entity",
                project_id=project.id,
                tenant_id=project.tenant_id,
                definitions_by_name={},
                operation=operation,  # type: ignore[arg-type]
            )
            for key, value in (("salary", "high"), ("grade", "a"))
        ]
        statement = (
            select(col(Entity.id))
            .where(col(Entity.project_id) == project.id)
            .where(or_(*(clause for group in groups for clause in group)))
        )
        return set(db_session.scalars(statement))

    with tenant_scope(project.tenant_id), principal_scope(reader):
        assert matching("read") == {salary_refused.id, grade_refused.id}
        # Each group's gate binds its own property: neither refused value matches.
        assert matching("export") == set()
    grant_principal(db_session, defined, reader, "export")
    with tenant_scope(project.tenant_id), principal_scope(reader):
        assert matching("export") == {salary_refused.id, grade_refused.id}


def test_rendering_rejoins_readable_values_and_withholds_refused_fields_and_summary(
    db_session: Session, project: Project, normal_user: User
) -> None:
    entity = _entity(db_session, project, "A athlete", salary=10, nickname="Ace")
    defined = define_dimension(db_session, project, "release", ["payroll", "agents"])
    with owner_role(db_session):
        set_rule_properties(
            db_session,
            project.id,
            AssetKind.ENTITY,
            entity.id,
            uuid.uuid4(),
            {"salary": _requirement(defined, ("payroll",))},
        )
    restrict_operation(
        db_session, defined, "entity", entity.id, "agent", "agents", property_name="nickname"
    )
    restrict_operation(
        db_session, defined, "entity", entity.id, "embed", "agents", property_name="nickname"
    )
    reader = _member(db_session, project, normal_user)

    def rendered(operation: str = "read") -> dict:
        db_session.expire_all()
        row = db_session.get(Entity, entity.id)
        assert row is not None
        [result] = render_entities(db_session, project.id, [row], operation=operation)  # type: ignore[arg-type]
        return result

    with tenant_scope(project.tenant_id), principal_scope(reader):
        # An uncleared reader cannot read the protected value or its summary.
        read = rendered()
        assert "salary" not in read["properties"]
        assert read["properties"]["nickname"] == "Ace"
        agent = rendered("agent")
        assert "nickname" not in agent["properties"]
        assert agent["context_summary"] == ""
        with public_disclosure():
            public = rendered()
            assert "nickname" not in public["properties"]
            assert public["context_summary"] == ""

    grant_principal(db_session, defined, reader, "payroll")
    with tenant_scope(project.tenant_id), principal_scope(reader):
        read = rendered()
        assert read["properties"]["salary"] == 10
        assert read["context_summary"] == "A athlete summary"
        assert "nickname" not in rendered("agent")["properties"]
