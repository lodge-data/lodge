"""Linking many pairs at once behaves like linking each pair, in a fixed number of statements."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, select

from backend.core.ontology.branch_scope import branch_scope_clause, selected_branch_scope
from backend.core.ontology.registry.relationships import (
    create_relationship,
    create_relationships,
)
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.project_branch_changes import ProjectBranchChange
from backend.models.projects.projects import Project
from backend.modules.ontology.projection.contract import ProjectionContractError
from backend.tests.support.statements import Statements
from backend.tests.unit.branches.test_project_branch_relationship_endpoint_promotion import _branch
from backend.tests.unit.branches.test_registry_relationship_branch_copy import _envelope

pytestmark = pytest.mark.unit

_TYPE = "has_research_case"


def _records(session: Session, project: Project, count: int, kind: str) -> list[Entity]:
    rows = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type=kind,
            canonical_name=f"{kind} {index}",
            properties={},
        )
        for index in range(count)
    ]
    session.add_all(rows)
    session.commit()
    return rows


def _visible_edges(session: Session, source_id: uuid.UUID) -> list[EntityRelationship]:
    return list(
        session.exec(
            select(EntityRelationship).where(
                EntityRelationship.from_entity_id == source_id,
                EntityRelationship.relationship_type == _TYPE,
                branch_scope_clause(EntityRelationship),
            )
        ).all()
    )


def _statements_to_link(session: Session, project: Project, count: int) -> int:
    (source,) = _records(session, project, 1, "person")
    pairs = [(source.id, t.id) for t in _records(session, project, count, "research_case")]
    envelope = _envelope(session, project)
    # Cold endpoints, as a run that read them in another transaction sees them.
    session.expire_all()
    with Statements(session.get_bind()) as statements:
        create_relationships(session, project.id, pairs, _TYPE, projection_envelope=envelope)
        session.flush()
    assert len(_visible_edges(session, pairs[0][0])) == count
    return len(statements.seen)


def test_linking_many_records_costs_the_same_statements_as_linking_a_few(
    db_session: Session, project: Project
) -> None:
    assert _statements_to_link(db_session, project, 60) == _statements_to_link(
        db_session, project, 3
    )


def test_existing_links_are_reused_and_new_ones_added_in_pair_order(
    db_session: Session, project: Project
) -> None:
    (source,) = _records(db_session, project, 1, "person")
    first, second, third = _records(db_session, project, 3, "research_case")
    existing = create_relationship(
        db_session,
        project_id=project.id,
        from_entity_id=source.id,
        to_entity_id=second.id,
        relationship_type=_TYPE,
        projection_envelope=_envelope(db_session, project),
    )
    db_session.commit()

    linked = create_relationships(
        db_session,
        project.id,
        [
            (source.id, third.id),
            (source.id, second.id),
            (source.id, first.id),
            (source.id, third.id),
        ],
        _TYPE,
        {"status": "open"},
        projection_envelope=_envelope(db_session, project),
    )
    db_session.commit()

    assert [rel.to_entity_id for rel in linked] == [third.id, second.id, first.id, third.id]
    assert linked[1].id == existing.id
    assert linked[0] is linked[3]
    assert {rel.to_entity_id for rel in _visible_edges(db_session, source.id)} == {
        first.id,
        second.id,
        third.id,
    }
    assert linked[0].properties == {"status": "open"}
    assert all(rel.projection_run_id is not None for rel in linked)


def test_a_self_link_or_an_unknown_record_fails_before_any_link(
    db_session: Session, project: Project
) -> None:
    (source,) = _records(db_session, project, 1, "person")
    (target,) = _records(db_session, project, 1, "research_case")

    with pytest.raises(ProjectionContractError, match="distinct"):
        create_relationships(
            db_session,
            project.id,
            [(source.id, target.id), (source.id, source.id)],
            _TYPE,
            projection_envelope=_envelope(db_session, project),
        )
    with pytest.raises(ProjectionContractError, match="does not belong"):
        create_relationships(
            db_session,
            project.id,
            [(source.id, target.id), (source.id, uuid.uuid4())],
            _TYPE,
            projection_envelope=_envelope(db_session, project),
        )
    assert _visible_edges(db_session, source.id) == []


def test_on_a_branch_a_main_link_becomes_a_working_copy_and_new_links_are_recorded(
    db_session: Session, project: Project
) -> None:
    (source,) = _records(db_session, project, 1, "person")
    on_main, new = _records(db_session, project, 2, "research_case")
    main = create_relationship(
        db_session,
        project_id=project.id,
        from_entity_id=source.id,
        to_entity_id=on_main.id,
        relationship_type=_TYPE,
        projection_envelope=_envelope(db_session, project),
    )
    db_session.commit()
    main_id = main.id
    branch = _branch(db_session, project, "Batch on a branch")

    with selected_branch_scope(branch.id):
        working, added = create_relationships(
            db_session,
            project.id,
            [(source.id, on_main.id), (source.id, new.id)],
            _TYPE,
            projection_envelope=_envelope(db_session, project),
        )
        db_session.commit()
        visible = {rel.id for rel in _visible_edges(db_session, source.id)}

    assert working.id != main_id
    assert working.project_branch_id == branch.id
    assert added.project_branch_id == branch.id
    assert visible == {working.id, added.id}
    recorded = db_session.exec(
        select(ProjectBranchChange.resource_id).where(
            ProjectBranchChange.branch_id == branch.id,
            ProjectBranchChange.resource_kind == "relationship",
        )
    ).all()
    assert added.id in set(recorded)
    assert [rel.id for rel in _visible_edges(db_session, source.id)] == [main_id]
