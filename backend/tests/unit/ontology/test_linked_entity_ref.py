"""linked:<relationship_type> entity refs in operation effects.

The ref resolves the single entity connected to the operation target via the
named relationship (either direction) so approve/send actions can update the
linked contact's state without parameter plumbing. Zero links and ambiguous
links are loud config errors, never a silent pick.
"""

from __future__ import annotations

import pytest
from sqlmodel import Session

from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.projects.projects import Project
from backend.modules.ontology.operations.effect_validation import (
    validate_effect_schema,
)
from backend.modules.ontology.operations.effects import _EffectContext, _resolve_entity_ref
from backend.modules.ontology.operations.errors import OperationValidationError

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
