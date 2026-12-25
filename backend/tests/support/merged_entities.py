"""Entities merged into a survivor through an active revision, as resolution leaves them."""

from __future__ import annotations

from sqlmodel import Session

from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import (
    GRAPH_REVISION_ACTIVE,
    EntityGraphRevision,
)
from backend.models.projects.projects import Project
from backend.tests.unit.access.test_revision_effective_membership_store import (
    _entities,
    _member,
    _revision,
)


def make_entities(session: Session, project: Project, count: int) -> list[Entity]:
    return _entities(session, project, count)


def merge_into(
    session: Session, project: Project, survivor: Entity, *members: Entity, number: int = 1
) -> EntityGraphRevision:
    """Make ``survivor`` answer for ``members`` in the project's active revision.

    Each member stays as an archived row behind the membership, the state every
    resolution merge leaves.
    """

    revision = _revision(session, project, number, GRAPH_REVISION_ACTIVE)
    for member in members:
        _member(session, project, revision, canonical=survivor, member=member)
        member.archived_at = utcnow()
        session.add(member)
    project.active_entity_graph_revision_id = revision.id
    session.add(project)
    session.commit()
    return revision
