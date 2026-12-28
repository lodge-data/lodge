"""linked:<relationship_type> entity refs in operation effects.

The ref resolves the single entity connected to the operation target via the
named relationship (either direction) so approve/send actions can update the
linked contact's state without parameter plumbing. Zero links and ambiguous
links are loud config errors, never a silent pick.
"""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.core.ontology.branch_scope import selected_branch_scope, visible_scoped_row_or_none
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.ontology.operations.effect_validation import (
    validate_effect_schema,
)
from backend.modules.ontology.operations.effects import (
    _EffectContext,
    _resolve_entity_ref,
    _resolve_entity_refs,
)
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.object_state import (
    delete_branch_relationship,
    ensure_branch_entity,
    ensure_branch_relationship,
)

pytestmark = pytest.mark.unit


def _entity(project: Project, name: str, entity_type: str) -> Entity:
    return Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type=entity_type,
        canonical_name=name,
        aliases=[],
        properties={},
        mention_count=1,
    )


def _link(project: Project, source: Entity, target: Entity, rel: str) -> EntityRelationship:
    return EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=source.id,
        to_entity_id=target.id,
        relationship_type=rel,
        properties={},
    )


def _context(target: Entity) -> _EffectContext:
    return _EffectContext(target=target)


def _run(project: Project, target: Entity):
    from types import SimpleNamespace

    return SimpleNamespace(
        parameters={},
        project_id=project.id,
        tenant_id=project.tenant_id,
        target_entity_id=target.id,
    )


def test_linked_ref_resolves_single_link(db_session: Session, project: Project) -> None:
    draft = _entity(project, "Draft", "email_draft")
    person = _entity(project, "Fr. Quennell", "person")
    db_session.add_all([draft, person])
    db_session.flush()
    db_session.add(_link(project, draft, person, "drafted_to"))
    db_session.commit()

    resolved = _resolve_entity_ref(
        db_session, _run(project, draft), _context(draft), "linked:drafted_to"
    )
    assert resolved.id == person.id


def test_linked_ref_zero_links_is_loud(db_session: Session, project: Project) -> None:
    draft = _entity(project, "Draft", "email_draft")
    db_session.add(draft)
    db_session.commit()
    with pytest.raises(OperationValidationError, match="no drafted_to link"):
        _resolve_entity_ref(db_session, _run(project, draft), _context(draft), "linked:drafted_to")


def test_linked_ref_ambiguous_is_loud(db_session: Session, project: Project) -> None:
    draft = _entity(project, "Draft", "email_draft")
    a = _entity(project, "A", "person")
    b = _entity(project, "B", "person")
    db_session.add_all([draft, a, b])
    db_session.flush()
    db_session.add_all(
        [_link(project, draft, a, "drafted_to"), _link(project, draft, b, "drafted_to")]
    )
    db_session.commit()
    with pytest.raises(OperationValidationError, match="multiple drafted_to"):
        _resolve_entity_ref(db_session, _run(project, draft), _context(draft), "linked:drafted_to")


def test_schema_validation_accepts_linked_ref(db_session: Session, project: Project) -> None:
    validate_effect_schema(
        db_session,
        project=project,
        target_entity_type="email_draft",
        effect_schema={
            "version": 1,
            "effects": [
                {
                    "kind": "update_entity_state",
                    "entity_ref": "linked:drafted_to",
                    "state": "contacted",
                }
            ],
        },
    )


@pytest.fixture
def branch(db_session: Session, project: Project, admin_user: User) -> ProjectBranch:
    row = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Touchpoints",
        created_by=admin_user.id,
    )
    db_session.add(row)
    db_session.commit()
    return row


@pytest.mark.parametrize("linked_first", [True, False])
@pytest.mark.parametrize("person_changed", [True, False])
@pytest.mark.parametrize("ref", ["linked:record_for", "linked_all:record_for"])
def test_a_record_changed_on_a_branch_keeps_every_link_the_branch_shows(
    db_session: Session,
    project: Project,
    branch: ProjectBranch,
    linked_first: bool,
    person_changed: bool,
    ref: str,
) -> None:
    """Main can link two records before or after a branch changes either of them."""
    athlete = _entity(project, "Athlete", "athlete")
    person = _entity(project, "Person", "person")
    db_session.add_all([athlete, person])
    db_session.flush()
    link = _link(project, athlete, person, "record_for")
    if linked_first:
        db_session.add(link)
    db_session.commit()

    athlete_id, person_id, branch_id = athlete.id, person.id, branch.id
    project_id = project.id

    with selected_branch_scope(branch_id):
        working_id = ensure_branch_entity(db_session, athlete).id
        expected_id = ensure_branch_entity(db_session, person).id if person_changed else person_id
        db_session.commit()
    assert working_id != athlete_id
    if not linked_first:
        db_session.add(link)
        db_session.commit()

    def linked_to(target_id: uuid.UUID) -> list[uuid.UUID]:
        target = visible_scoped_row_or_none(db_session, Entity, target_id)
        run = _run(db_session.get(Project, project_id), target)
        return [row.id for row in _resolve_entity_refs(db_session, run, _context(target), ref)]

    db_session.expunge_all()
    with selected_branch_scope(branch_id):
        assert linked_to(working_id) == [expected_id]
    db_session.expunge_all()
    # Main never sees the branch's copies.
    assert linked_to(athlete_id) == [person_id]


def test_a_link_removed_on_the_branch_stays_removed_there(
    db_session: Session, project: Project, branch: ProjectBranch
) -> None:
    athlete = _entity(project, "Athlete", "athlete")
    person = _entity(project, "Person", "person")
    db_session.add_all([athlete, person])
    db_session.flush()
    link = _link(project, athlete, person, "record_for")
    db_session.add(link)
    db_session.commit()
    with selected_branch_scope(branch.id):
        working = ensure_branch_entity(db_session, athlete)
        delete_branch_relationship(db_session, ensure_branch_relationship(db_session, link))
        db_session.commit()
        assert (
            _resolve_entity_refs(
                db_session, _run(project, working), _context(working), "linked_all:record_for"
            )
            == []
        )
