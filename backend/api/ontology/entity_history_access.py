"""Resolve saved timeline links through the selected revision before authorization."""

from __future__ import annotations

import uuid
from contextlib import ExitStack

from fastapi import HTTPException
from sqlmodel import Session

from backend.api.deps import verify_project_access
from backend.api.ontology.entity_ref_reads import owning_project_or_404, raise_if_deleted
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.core.ontology.owner_scope import owner_main_scope
from backend.models.knowledge.entities import Entity
from backend.modules.ontology.read_models.revision_entity_lookup import (
    canonical_entity_id_for_entity,
)


def read_history_targets(
    session: Session,
    stack: ExitStack,
    *,
    entity_id: uuid.UUID,
    project_id: uuid.UUID | None,
    user: AuthUser,
) -> tuple[Entity, ...]:
    """``entity_history_targets`` for a route: on the owner's Main, answering 410 for a deleted id.

    The entity is found in its owning project (the one named, else its row's or
    tombstone's), on that project's Main when the selected branch belongs to
    another project. ``stack`` holds that scope for the rest of the read. An id
    that names no live record answers 410 with its tombstone when it was deleted
    and the caller can read its project, else 404. The caller still authorizes
    every returned target.
    """

    owning = owning_project_or_404(session, entity_id, project_id, detail="Entity not found.")
    stack.enter_context(owner_main_scope(owning, session))
    try:
        return entity_history_targets(session, entity_id, project_id=owning)
    except HTTPException as exc:
        if exc.status_code != 404:
            raise
        verify_project_access(
            session, owning, user, capability="ontology.data.read", detail=exc.detail
        )
        raise_if_deleted(session, entity_id=entity_id, project_id=owning, user=user)
        raise


def entity_history_targets(
    session: Session, entity_id: uuid.UUID, *, project_id: uuid.UUID | None
) -> tuple[Entity, ...]:
    """Return source and canonical records; callers must authorize every target.

    A retired member is a usable link only while the selected active revision
    maps it to a live entity in the same project and tenant. Ordinary archives
    remain hidden. Loading both records through the branch overlay also keeps
    saved links from crossing into a different working branch.
    """
    source = visible_scoped_row_or_none(session, Entity, entity_id)
    if source is None or (project_id is not None and source.project_id != project_id):
        raise HTTPException(status_code=404, detail="Entity not found.")
    canonical_id = canonical_entity_id_for_entity(session, source.id)
    canonical = visible_scoped_row_or_none(session, Entity, canonical_id) if canonical_id else None
    if (
        canonical is None
        or canonical.archived_at is not None
        or canonical.project_id != source.project_id
        or canonical.tenant_id != source.tenant_id
    ):
        raise HTTPException(status_code=404, detail="Entity not found.")
    return (source,) if canonical.id == source.id else (source, canonical)
