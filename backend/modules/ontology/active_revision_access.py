"""Lightweight active entity graph revision accessors.

Main's active revision is ``projects.active_entity_graph_revision_id``; a
branch's is ``project_branches.active_entity_graph_revision_id``, and a branch
that has not activated one reads Main's. Every reader and writer goes through
:func:`active_entity_graph_revision_pointer` and
:func:`set_active_entity_graph_revision_pointer`, so resolution inside a branch
never moves Main's pointer: Main cannot see a branch revision, and a pointer
naming one resolved to nothing and dropped all of Main's resolution.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import func, text
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.branch_visibility import is_main_owned
from backend.models.knowledge.identity_resolution import (
    GRAPH_REVISION_ACTIVE,
    EntityGraphEffectiveMembershipCompletion,
    EntityGraphRevision,
)
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project


def active_entity_graph_revision_pointer(
    session: Session,
    *,
    project_id: uuid.UUID,
) -> uuid.UUID | None:
    """The raw active revision pointer of the selected scope, unvalidated.

    The checked-out branch's own pointer when it has activated a revision,
    otherwise Main's.
    """

    branch_id = current_project_branch_id()
    if branch_id is not None:
        branch = session.get(ProjectBranch, branch_id)
        if (
            branch is not None
            and branch.project_id == project_id
            and branch.active_entity_graph_revision_id is not None
        ):
            return branch.active_entity_graph_revision_id
    project = session.get(Project, project_id)
    return project.active_entity_graph_revision_id if project is not None else None


def ensure_active_entity_graph_revision(session: Session, project: Project) -> None:
    """Give the selected scope a baseline revision when it has none.

    A scope that already has one takes no lock. Revision compiles, merges and
    reviews hold the project's revision lock while they work, and an ordinary
    save must not wait for them to learn that there is nothing to create.
    """
    pointer = active_entity_graph_revision_pointer(session, project_id=project.id)
    if pointer is not None and session.get(EntityGraphRevision, pointer) is not None:
        return
    # Lazy import: the revision lifecycle imports this module.
    from backend.modules.ontology.identity_resolution.revisions.revisions_lifecycle_ops import (
        ensure_baseline_entity_graph_revision,
    )

    ensure_baseline_entity_graph_revision(
        session, tenant_id=project.tenant_id, project_id=project.id
    )


def set_active_entity_graph_revision_pointer(
    session: Session,
    *,
    revision: EntityGraphRevision,
) -> None:
    """Point the revision's owner at it: Main's project row, or its branch's row."""

    if is_main_owned(revision, session):
        owner: Project | ProjectBranch | None = session.get(Project, revision.project_id)
    else:
        owner = session.get(ProjectBranch, revision.project_branch_id)
    if owner is None:
        return
    owner.active_entity_graph_revision_id = revision.id
    session.add(owner)


def _active_revision_states(
    session: Session, project_ids: tuple[uuid.UUID, ...]
) -> dict[uuid.UUID, tuple[uuid.UUID, bool]]:
    """One query: each project's scope pointer, validated against its revision row,
    together with whether its effective membership set is certified.

    The scope pointer is the checked-out branch's own, else Main's. The ORM
    scope filter on ``EntityGraphRevision`` keeps a revision the selected
    scope cannot see out of the answer.
    """

    branch_id = current_project_branch_id()
    pointer = (
        col(Project.active_entity_graph_revision_id)
        if branch_id is None
        else func.coalesce(
            col(ProjectBranch.active_entity_graph_revision_id),
            col(Project.active_entity_graph_revision_id),
        )
    )
    statement = select(
        Project.id,
        EntityGraphRevision.id,
        EntityGraphRevision.tenant_id,
        col(EntityGraphEffectiveMembershipCompletion.id).is_not(None),
    )
    if branch_id is not None:
        statement = statement.outerjoin(
            ProjectBranch,
            (col(ProjectBranch.id) == branch_id)
            & (col(ProjectBranch.project_id) == col(Project.id)),
        )
    rows = session.exec(
        statement.join(EntityGraphRevision, col(EntityGraphRevision.id) == pointer)
        .outerjoin(
            EntityGraphEffectiveMembershipCompletion,
            col(EntityGraphEffectiveMembershipCompletion.revision_id)
            == col(EntityGraphRevision.id),
        )
        .where(col(Project.id).in_(project_ids))
        .where(col(EntityGraphRevision.project_id) == col(Project.id))
        .where(col(EntityGraphRevision.tenant_id).is_not_distinct_from(col(Project.tenant_id)))
        .where(col(EntityGraphRevision.status) == GRAPH_REVISION_ACTIVE)
    ).all()
    for _project_id, revision_id, tenant_id, certified in rows:
        if not certified:
            _request_certification(revision_id, tenant_id)
    return {
        project_id: (revision_id, bool(certified))
        for project_id, revision_id, _tenant, certified in rows
    }


def _active_revision_ids(
    session: Session, project_ids: tuple[uuid.UUID, ...]
) -> dict[uuid.UUID, uuid.UUID]:
    return {
        project_id: revision_id
        for project_id, (revision_id, _certified) in _active_revision_states(
            session, project_ids
        ).items()
    }


def active_entity_graph_revision_with_certification(
    session: Session,
    *,
    project_id: uuid.UUID,
) -> tuple[uuid.UUID | None, bool]:
    """Return ``(active_revision_id, certified)`` in one query."""

    found = _active_revision_states(session, (project_id,)).get(project_id)
    if found is None:
        return None, False
    return found


def _request_certification(revision_id: uuid.UUID, tenant_id: uuid.UUID | None) -> None:
    """An active revision without a persisted effective set: ask a worker once.

    Every read of it otherwise walks the revision chain inside its own
    statement; the walk stays the answer until the worker certifies the set.
    """

    from backend.modules.ontology.identity_resolution.revisions.revision_effective_certify import (
        request_effective_membership_certification,
    )

    request_effective_membership_certification(revision_id=revision_id, tenant_id=tenant_id)


def active_entity_graph_revision_id(
    session: Session,
    *,
    project_id: uuid.UUID,
) -> uuid.UUID | None:
    return _active_revision_ids(session, (project_id,)).get(project_id)


def active_entity_graph_revision(
    session: Session,
    *,
    project_id: uuid.UUID,
) -> EntityGraphRevision | None:
    revision_id = active_entity_graph_revision_id(session, project_id=project_id)
    if revision_id is None:
        return None
    return session.get(EntityGraphRevision, revision_id)


def active_entity_graph_revision_ids(
    session: Session,
    *,
    project_ids: tuple[uuid.UUID, ...],
) -> dict[uuid.UUID, uuid.UUID]:
    """Validated active revision IDs of the selected scope for several projects."""

    return _active_revision_ids(session, project_ids) if project_ids else {}


def project_active_entity_graph_revision_pointer(project: Project) -> uuid.UUID | None:
    """Main's raw revision pointer, for diagnostics that audit Main's own state."""

    return project.active_entity_graph_revision_id


@dataclass(frozen=True)
class UncertifiedRevision:
    revision_id: uuid.UUID
    tenant_id: uuid.UUID | None


# Pointers, not status='active': branch-scoped duplicates make a status lookup
# return revisions nothing reads. A branch revision is read through its
# branch's pointer, Main's through the project's.
_UNCERTIFIED_ACTIVE_SQL = """
SELECT revision.id, revision.tenant_id
FROM (
    SELECT active_entity_graph_revision_id AS revision_id FROM projects
    WHERE active_entity_graph_revision_id IS NOT NULL
    UNION
    SELECT active_entity_graph_revision_id FROM project_branches
    WHERE active_entity_graph_revision_id IS NOT NULL
) pointer
JOIN entity_graph_revisions revision ON revision.id = pointer.revision_id
WHERE revision.status = :active
  AND NOT EXISTS (
      SELECT 1 FROM entity_graph_effective_membership_completions completion
      WHERE completion.revision_id = revision.id
  )
ORDER BY revision.activated_at DESC NULLS LAST, revision.id
LIMIT :limit
"""


def uncertified_active_revisions(session: Session, *, limit: int) -> list[UncertifiedRevision]:
    """Active revisions some pointer names that have no completion certificate."""

    rows = session.execute(
        text(_UNCERTIFIED_ACTIVE_SQL), {"active": GRAPH_REVISION_ACTIVE, "limit": limit}
    ).all()
    return [UncertifiedRevision(revision_id=row[0], tenant_id=row[1]) for row in rows]
