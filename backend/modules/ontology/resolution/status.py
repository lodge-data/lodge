"""Per-entity resolution coverage state for display surfaces.

Duplicate entities are expected between ingest and the next resolution
pass; surfacing whether resolution has actually seen an entity yet keeps
reviewers from reading in-flight duplicates as resolution failures.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.ontology.branch_visibility import owner_of
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import (
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.modules.ontology.asset_contracts.types import (
    ENTITY_RESOLUTION_CONTRACT_WILDCARD,
)
from backend.modules.project_branches.copy_on_write import logical_resource_ids_for_branch

RESOLUTION_STATE_RESOLVED = "resolved"
RESOLUTION_STATE_PENDING = "pending"
RESOLUTION_STATE_UNGOVERNED = "ungoverned"

RESOLUTION_RUN_COMPLETED = "completed"


def _as_utc(value: datetime) -> datetime:
    """Run and entity timestamps differ in tz-awareness across models."""

    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def entity_resolution_state(session: Session, entity: Entity) -> str:
    """Classify an entity's resolution coverage.

    - ``resolved``: a resolution run for the entity's type completed
      after the entity was created, so duplicates that remain were
      deliberately kept or queued for review.
    - ``pending``: the type is governed by an enabled contract but no
      run has completed since this entity appeared; duplicates are
      expected until the next pass.
    - ``ungoverned``: no enabled resolution contract covers the type,
      so nothing will ever merge it.
    """

    # The wildcard ('*') contract governs every entity type, and its runs are
    # stamped '*'; an exact-name lookup would read every entity in a
    # wildcard-governed project as ungoverned.
    governing_type_names = [entity.entity_type, ENTITY_RESOLUTION_CONTRACT_WILDCARD]
    contract_exists = session.exec(
        select(EntityResolutionContract.id)
        .where(col(EntityResolutionContract.project_id) == entity.project_id)
        .where(col(EntityResolutionContract.entity_type_name).in_(governing_type_names))
        .where(col(EntityResolutionContract.enabled).is_(True))
        .limit(1)
    ).first()
    if contract_exists is None:
        return RESOLUTION_STATE_UNGOVERNED
    owner = owner_of(entity, session)
    scopes = {owner: entity.created_at}
    if owner is not None:
        logical_ids = logical_resource_ids_for_branch(
            session,
            branch_id=owner,
            project_id=entity.project_id,
            resource_kind="entity",
            resource_ids={entity.id},
        )
        if entity.id in logical_ids:
            with selected_branch_scope(None):
                original = session.get(Entity, logical_ids[entity.id])
            if (
                original is not None
                and original.project_id == entity.project_id
                and original.tenant_id == entity.tenant_id
            ):
                scopes[None] = original.created_at
    for scope, created_at in scopes.items():
        # Runtime rows are exact-scoped. Inherited entities and their working
        # copies retain Main coverage; new branch entities cannot borrow it.
        with selected_branch_scope(scope):
            value = session.exec(
                select(EntityResolutionRun.created_at)
                .where(col(EntityResolutionRun.project_id) == entity.project_id)
                .where(col(EntityResolutionRun.tenant_id).is_not_distinct_from(entity.tenant_id))
                .where(col(EntityResolutionRun.entity_type_name).in_(governing_type_names))
                .where(col(EntityResolutionRun.status) == RESOLUTION_RUN_COMPLETED)
                .order_by(col(EntityResolutionRun.created_at).desc())
                .limit(1)
            ).first()
        if value is not None and _as_utc(value) >= _as_utc(created_at):
            return RESOLUTION_STATE_RESOLVED
    return RESOLUTION_STATE_PENDING
