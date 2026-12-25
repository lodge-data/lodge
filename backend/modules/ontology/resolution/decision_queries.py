"""Read-side queries and queue maintenance for entity-resolution decisions."""

from __future__ import annotations

import uuid
from collections.abc import Collection
from typing import TypeVar

from sqlalchemy import Select, and_, case, func, or_
from sqlalchemy.orm import aliased
from sqlmodel import Session, col, select

import backend.modules.ontology.resolution.helpers as helpers
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_PROPOSED,
    EntityResolutionDecision,
)
from backend.models.knowledge.identity_resolution import (
    ACTIVE_RESOLUTION_RUN_STATUSES,
    RESOLUTION_RUN_CANCELLING,
    RESOLUTION_RUN_PENDING,
    RESOLUTION_RUN_QUEUED,
    RESOLUTION_RUN_RUNNING,
    EntityResolutionRun,
)
from backend.models.knowledge.identity_resolution_constants import (
    CROSS_PROJECT_LINK_SOURCE_KIND,
)
from backend.modules.ontology.asset_contracts.types import (
    ENTITY_RESOLUTION_CONTRACT_WILDCARD,
)
from backend.modules.ontology.resolution.decision_errors import (
    ResolutionDecisionNotFoundError,
)

_SelectT = TypeVar("_SelectT", bound=Select)


def _join_live_entity_pair(stmt: _SelectT) -> _SelectT:
    """Restrict decision rows to pairs whose entities are both unarchived.

    A proposed decision is only reviewable while both sides are live, so every
    proposed-facing query (queue listing, queue counts) must share this filter.
    """

    source_entity = aliased(Entity)
    candidate_entity = aliased(Entity)
    return (
        stmt.join(
            source_entity,
            col(EntityResolutionDecision.source_entity_id) == col(source_entity.id),
        )
        .join(
            candidate_entity,
            col(EntityResolutionDecision.candidate_entity_id) == col(candidate_entity.id),
        )
        .where(col(source_entity.archived_at).is_(None))
        .where(col(candidate_entity.archived_at).is_(None))
    )


def list_decisions(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    status: str | None = None,
    entity_type_name: str | None = None,
    offset: int = 0,
    limit: int = 100,
    readable_target_projects: Collection[uuid.UUID] | None = None,
) -> list[EntityResolutionDecision]:
    """One page of the project's decisions, newest first.

    ``readable_target_projects``, when given, keeps only the cross-project
    decisions whose other project is in it, so a reader's page is filled with
    rows they may see instead of being cut short after paging.
    """

    if project_id is None:
        raise ValueError("project_id is required for ontology resolution decisions")
    stmt = select(EntityResolutionDecision).order_by(
        col(EntityResolutionDecision.updated_at).desc(),
        col(EntityResolutionDecision.id).desc(),
    )
    stmt = helpers.tenant_filter(stmt, EntityResolutionDecision, tenant_id)
    stmt = stmt.where(col(EntityResolutionDecision.project_id) == project_id)
    if status is not None:
        stmt = stmt.where(col(EntityResolutionDecision.status) == status)
        if status == RESOLUTION_DECISION_PROPOSED:
            stmt = _join_live_entity_pair(stmt)
    if entity_type_name is not None:
        stmt = stmt.where(_entity_type_scope_filter(entity_type_name))
    if readable_target_projects is not None:
        stmt = stmt.where(
            or_(
                col(EntityResolutionDecision.source_kind) != CROSS_PROJECT_LINK_SOURCE_KIND,
                and_(
                    EntityResolutionDecision.prediction_metadata["target_project_id"].astext.in_(
                        sorted(str(project) for project in readable_target_projects)
                    ),
                    select(Entity.id)
                    .where(
                        Entity.id == EntityResolutionDecision.source_entity_id,
                        Entity.project_id == project_id,
                    )
                    .exists(),
                    select(Entity.id)
                    .where(
                        Entity.id == EntityResolutionDecision.candidate_entity_id,
                        col(Entity.project_id).in_(readable_target_projects),
                    )
                    .exists(),
                ),
            )
        )
    if offset < 0:
        raise ValueError("offset must not be negative")
    return list(session.scalars(stmt.offset(offset).limit(limit)).all())


def _entity_type_scope_filter(entity_type_name: str):
    """Match decisions stamped with the concrete type OR wildcard-stamped
    decisions whose endpoints are of that type.

    Automated wildcard-contract decisions carry entity_type_name '*', so a
    concrete filter must reach them through the endpoint entities (live type
    first, point-in-time snapshot for retired endpoints).
    """

    source_entity = aliased(Entity)
    candidate_entity = aliased(Entity)
    endpoint_type_matches = or_(
        select(source_entity.id)
        .where(col(source_entity.id) == col(EntityResolutionDecision.source_entity_id))
        .where(col(source_entity.entity_type) == entity_type_name)
        .exists(),
        select(candidate_entity.id)
        .where(col(candidate_entity.id) == col(EntityResolutionDecision.candidate_entity_id))
        .where(col(candidate_entity.entity_type) == entity_type_name)
        .exists(),
        EntityResolutionDecision.source_entity_snapshot["entity_type"].astext == entity_type_name,
        EntityResolutionDecision.candidate_entity_snapshot["entity_type"].astext
        == entity_type_name,
    )
    return or_(
        col(EntityResolutionDecision.entity_type_name) == entity_type_name,
        and_(
            col(EntityResolutionDecision.entity_type_name) == ENTITY_RESOLUTION_CONTRACT_WILDCARD,
            endpoint_type_matches,
        ),
    )


def decision_stats(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
) -> dict[str, dict[str, int]]:
    """Queue-level decision counts: totals by status, open pairs by entity type.

    The proposed count applies the same archived-entity exclusion as
    ``list_decisions(status="proposed")`` so it matches the review queue.
    """

    by_status_stmt = (
        select(col(EntityResolutionDecision.status), func.count())
        .where(col(EntityResolutionDecision.status) != RESOLUTION_DECISION_PROPOSED)
        .group_by(col(EntityResolutionDecision.status))
    )
    by_status_stmt = helpers.tenant_filter(by_status_stmt, EntityResolutionDecision, tenant_id)
    by_status_stmt = by_status_stmt.where(col(EntityResolutionDecision.project_id) == project_id)
    by_status = {status: int(count) for status, count in session.execute(by_status_stmt).all()}

    proposed_stmt = _join_live_entity_pair(
        select(col(EntityResolutionDecision.entity_type_name), func.count())
        .where(col(EntityResolutionDecision.status) == RESOLUTION_DECISION_PROPOSED)
        .group_by(col(EntityResolutionDecision.entity_type_name))
        .order_by(func.count().desc())
    )
    proposed_stmt = helpers.tenant_filter(proposed_stmt, EntityResolutionDecision, tenant_id)
    proposed_stmt = proposed_stmt.where(col(EntityResolutionDecision.project_id) == project_id)
    proposed_by_type = {name: int(count) for name, count in session.execute(proposed_stmt).all()}
    by_status[RESOLUTION_DECISION_PROPOSED] = sum(proposed_by_type.values())
    return {"by_status": by_status, "proposed_by_type": proposed_by_type}


# Most advanced first. A type shows one run state, so a type with a running
# pass and a queued follow-up reads as running.
_ACTIVE_RUN_PRECEDENCE: tuple[str, ...] = (
    RESOLUTION_RUN_RUNNING,
    RESOLUTION_RUN_CANCELLING,
    RESOLUTION_RUN_QUEUED,
    RESOLUTION_RUN_PENDING,
)
_ACTIVE_RUN_RANK = {status: rank for rank, status in enumerate(_ACTIVE_RUN_PRECEDENCE)}
# A new unfinished status must be ranked here, or the stats read would fail on it.
if set(_ACTIVE_RUN_PRECEDENCE) != set(ACTIVE_RESOLUTION_RUN_STATUSES):
    raise RuntimeError("_ACTIVE_RUN_PRECEDENCE must rank every active resolution run status")


def active_run_status_by_type(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
) -> dict[str, str]:
    """The most advanced unfinished run status per entity type.

    One grouped read over the project/status index, at most one row per
    (type, active status). Branch scope applies through the ambient select hook,
    like every other ``entity_resolution_runs`` read.
    """

    stmt = (
        select(col(EntityResolutionRun.entity_type_name), col(EntityResolutionRun.status))
        .where(col(EntityResolutionRun.project_id) == project_id)
        .where(col(EntityResolutionRun.status).in_(_ACTIVE_RUN_PRECEDENCE))
        .group_by(col(EntityResolutionRun.entity_type_name), col(EntityResolutionRun.status))
    )
    stmt = helpers.tenant_filter(stmt, EntityResolutionRun, tenant_id)
    by_type: dict[str, str] = {}
    for entity_type_name, status in session.execute(stmt).all():
        current = by_type.get(entity_type_name, status)
        by_type[entity_type_name] = min(current, status, key=_ACTIVE_RUN_RANK.__getitem__)
    return by_type


def supersede_stale_open_decisions(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    actor_id: uuid.UUID | None = None,
) -> int:
    """Close proposed decisions whose endpoints are no longer reviewable."""

    if project_id is None:
        raise ValueError("project_id is required for ontology resolution decisions")

    # One set-based UPDATE. This runs on every review-queue page load, and the
    # previous per-row loop (load every proposed decision, then two entity
    # point-reads per row) took ~20s against a 97K-row queue. An endpoint is
    # inactive when this session sees its entity row archived;
    # ``retired_entity_id`` records the first inactive endpoint (source before
    # candidate, matching the loop it replaces).
    #
    # Both endpoint foreign keys are ON DELETE SET NULL, so a non-null endpoint
    # always names an existing row. A row this session cannot find is one
    # row-level security hides from the reader who opened the queue (a
    # restricted record, or a record of another project they cannot read), not a
    # retired one, and its decision stays open for a reviewer who can see it.
    def _endpoint_inactive(entity_id_col):
        return (
            select(Entity.id)
            .where(col(Entity.id) == entity_id_col)
            .where(col(Entity.archived_at).is_not(None))
            .exists()
        )

    source_inactive = _endpoint_inactive(col(EntityResolutionDecision.source_entity_id))
    candidate_inactive = _endpoint_inactive(col(EntityResolutionDecision.candidate_entity_id))

    tenant_clause = (
        col(EntityResolutionDecision.tenant_id).is_(None)
        if tenant_id is None
        else col(EntityResolutionDecision.tenant_id) == tenant_id
    )
    superseded = helpers.supersede_open_decisions(
        session,
        where=[
            col(EntityResolutionDecision.project_id) == project_id,
            tenant_clause,
            or_(source_inactive, candidate_inactive),
        ],
        retired_entity_id=case(
            (source_inactive, col(EntityResolutionDecision.source_entity_id)),
            else_=col(EntityResolutionDecision.candidate_entity_id),
        ),
        actor_id=actor_id,
        note="superseded because a resolution endpoint is no longer active",
    )
    if superseded:
        session.flush()
    return superseded


def get_decision(
    session: Session,
    *,
    decision_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    include_all_tenants: bool = False,
) -> EntityResolutionDecision:
    decision = session.get(EntityResolutionDecision, decision_id)
    if decision is None or (not include_all_tenants and decision.tenant_id != tenant_id):
        raise ResolutionDecisionNotFoundError("resolution decision not found")
    return decision


__all__ = [
    "list_decisions",
    "decision_stats",
    "supersede_stale_open_decisions",
    "get_decision",
]
