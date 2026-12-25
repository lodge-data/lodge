"""Request checks and read gates for resolution runs that link into another project.

``cross_project_request`` validates a run that matches this project's records to
another project's (``cross_project_resolution``) through the caller's own
credential before the run is queued. ``readable_cross_project_rows`` withholds the
candidates and decisions of such a run from a reader who cannot read the other
project or the other project's record, so the review payloads never show a record
the reader could not open.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Sequence
from typing import Optional, TypeVar

from fastapi import HTTPException, status
from sqlmodel import Session, col, select

from backend.api.admin_entity.resolution_run_requests import EntityResolutionRunCreate
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_lookup import branch_project_and_status
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.owner_scope import owner_main_scope
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_decisions import EntityResolutionDecision
from backend.models.knowledge.identity_resolution import (
    EntityResolutionCandidate,
    EntityResolutionContract,
)
from backend.models.knowledge.identity_resolution_constants import (
    CROSS_PROJECT_LINK_SOURCE_KIND,
)
from backend.modules.ontology.asset_contracts.types import ENTITY_RESOLUTION_CONTRACT_WILDCARD
from backend.modules.ontology.cross_project_resolution.access import (
    CrossProjectRunRefused,
    link_type,
    require_initiator_capabilities,
    require_projects,
)
from backend.modules.ontology.cross_project_resolution.links import (
    LINK_TYPE_KEY,
    SOURCE_TYPE_KEY,
    TARGET_PROJECT_KEY,
)

Row = TypeVar("Row", EntityResolutionDecision, EntityResolutionCandidate)


def cross_project_request(
    session: Session, *, body: EntityResolutionRunCreate, user: AuthUser
) -> Optional[dict[str, str]]:
    """The run's cross-project request, or ``None`` for an ordinary run."""

    if body.target_project_id is None or body.link_relationship_type is None:
        return None
    require_initiator_capabilities(
        session,
        user=user,
        source_project_id=body.project_id,
        target_project_id=body.target_project_id,
    )
    require_active_source_branch(session, body.project_id)
    entity_type_name = _run_entity_type(session, body)
    try:
        require_projects(
            session, source_project_id=body.project_id, target_project_id=body.target_project_id
        )
        link = link_type(
            session,
            source_project_id=body.project_id,
            target_project_id=body.target_project_id,
            relationship_type=body.link_relationship_type.strip().lower(),
            entity_type_name=entity_type_name,
        )
    except CrossProjectRunRefused as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    return {
        TARGET_PROJECT_KEY: str(body.target_project_id),
        LINK_TYPE_KEY: link.name,
        SOURCE_TYPE_KEY: link.source_entity_type,
    }


def require_active_source_branch(session: Session, project_id: uuid.UUID) -> uuid.UUID | None:
    """The selected branch, which must be an active branch of the source project."""

    branch_id = current_project_branch_id()
    if branch_id is not None and branch_project_and_status(branch_id, session) != (
        project_id,
        "active",
    ):
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Active source branch not found")
    return branch_id


def _run_entity_type(session: Session, body: EntityResolutionRunCreate) -> str:
    """The concrete entity type the run matches; a wildcard contract names none."""

    name = body.entity_type_name
    if name is None and body.contract_id is not None:
        contract = session.get(EntityResolutionContract, body.contract_id)
        name = contract.entity_type_name if contract is not None else None
    if not name or name == ENTITY_RESOLUTION_CONTRACT_WILDCARD:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="A cross-project resolution run needs a concrete entity_type_name.",
        )
    return name


Target = tuple[Optional[uuid.UUID], Optional[uuid.UUID]]


def readable_cross_project_rows(
    session: Session,
    rows: Sequence[Row],
    *,
    user: AuthUser,
    target_of: Callable[[Row], Optional[Target]],
) -> list[Row]:
    """``rows`` without the cross-project ones whose target the reader cannot read.

    ``target_of(row)`` is ``None`` for an ordinary row and ``(target project,
    target record)`` for a cross-project one. A cross-project row is kept only
    when both are known, the reader holds ``ontology.data.read`` on the target
    project, and row-level security shows them the record on that project's Main.
    """

    from backend.core.auth.asset_capability import verify_project_capability

    targets = {id(row): target_of(row) for row in rows}
    wanted: dict[uuid.UUID, set[uuid.UUID]] = {}
    for row in rows:
        target = targets[id(row)]
        if target is not None and target[0] is not None and target[1] is not None:
            wanted.setdefault(target[0], set()).add(target[1])
            if row.source_entity_id is not None:
                wanted.setdefault(row.project_id, set()).add(row.source_entity_id)
    visible: set[tuple[uuid.UUID, uuid.UUID]] = set()
    for project_id, entity_ids in wanted.items():
        try:
            verify_project_capability(session, project_id, user, "ontology.data.read")
        except HTTPException:
            continue
        with owner_main_scope(project_id, session):
            found = session.exec(
                select(Entity.id).where(
                    col(Entity.id).in_(sorted(entity_ids)), col(Entity.project_id) == project_id
                )
            ).all()
        visible.update((project_id, entity_id) for entity_id in found)
    return [
        row
        for row in rows
        if (target := targets[id(row)]) is None
        or (target in visible and (row.project_id, row.source_entity_id) in visible)
    ]


def review_entity_snapshots(
    session: Session, rows: Sequence[EntityResolutionDecision]
) -> dict[uuid.UUID, dict]:
    """Resolve both members through today's governed reads for this reviewer."""
    from backend.modules.ontology.record_rendering import render_entities

    by_project: dict[uuid.UUID, set[uuid.UUID]] = {}
    for row in rows:
        target = cross_project_target(
            row.source_kind, row.prediction_metadata or {}, row.candidate_entity_id
        )
        if target is None or row.source_entity_id is None:
            continue
        project, entity_id = target
        if project is not None and entity_id is not None:
            by_project.setdefault(project, set()).add(entity_id)
        by_project.setdefault(row.project_id, set()).add(row.source_entity_id)
    snapshots = {}
    for owner, ids in by_project.items():
        with owner_main_scope(owner, session):
            entities = session.exec(
                select(Entity).where(Entity.project_id == owner, col(Entity.id).in_(ids))
            ).all()
            for fields in render_entities(session, owner, entities):
                snapshots[fields["id"]] = {**fields, "project_id": owner}
    return snapshots


def readable_target_projects(
    session: Session, *, project_id: uuid.UUID, user: AuthUser
) -> list[uuid.UUID]:
    """The other projects of this project's cross-project decisions the reader may read."""

    from backend.core.auth.asset_capability import verify_project_capability

    target_key = EntityResolutionDecision.prediction_metadata[TARGET_PROJECT_KEY].astext
    referenced = session.exec(
        select(target_key)
        .where(
            col(EntityResolutionDecision.project_id) == project_id,
            col(EntityResolutionDecision.source_kind) == CROSS_PROJECT_LINK_SOURCE_KIND,
        )
        .distinct()
    ).all()
    readable: list[uuid.UUID] = []
    for raw in referenced:
        try:
            target_project_id = uuid.UUID(str(raw))
            verify_project_capability(session, target_project_id, user, "ontology.data.read")
        except (TypeError, ValueError, HTTPException):
            continue
        readable.append(target_project_id)
    return readable


def cross_project_target(
    source_kind: str, metadata: dict, entity_id: Optional[uuid.UUID]
) -> Optional[Target]:
    """``(target project, target record)`` of a cross-project row; ``None`` for others."""

    if source_kind != CROSS_PROJECT_LINK_SOURCE_KIND:
        return None
    try:
        project_id: Optional[uuid.UUID] = uuid.UUID(str(metadata.get(TARGET_PROJECT_KEY)))
    except (TypeError, ValueError):
        project_id = None
    return project_id, entity_id


def readable_candidates(
    session: Session, rows: Sequence[EntityResolutionCandidate], *, user: AuthUser
) -> list[EntityResolutionCandidate]:
    return readable_cross_project_rows(
        session,
        rows,
        user=user,
        target_of=lambda row: cross_project_target(
            row.source_kind, row.evidence or {}, row.candidate_entity_id
        ),
    )


def readable_decisions(
    session: Session, rows: Sequence[EntityResolutionDecision], *, user: AuthUser
) -> list[EntityResolutionDecision]:
    return readable_cross_project_rows(
        session,
        rows,
        user=user,
        target_of=lambda row: cross_project_target(
            row.source_kind, row.prediction_metadata or {}, row.candidate_entity_id
        ),
    )


__all__ = [
    "cross_project_request",
    "cross_project_target",
    "readable_candidates",
    "readable_cross_project_rows",
    "readable_decisions",
    "readable_target_projects",
    "require_active_source_branch",
]
