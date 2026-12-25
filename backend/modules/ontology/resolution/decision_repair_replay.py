"""Compile accepted resolution edges while honoring operator cannot-links."""

from __future__ import annotations

import uuid
from array import array
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Select, and_, bindparam, func, or_, text
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import branch_scope_clause
from backend.models.knowledge.entity_resolution_decisions import (
    RESOLUTION_DECISION_ACCEPTED,
    RESOLUTION_DECISION_REJECTED,
    EntityResolutionDecision,
)
from backend.models.knowledge.identity_resolution import EntityResolutionRun
from backend.modules.ontology.identity_resolution.revisions.revision_sql import (
    effective_revision_membership_cte,
)

_REPLAY_FETCH_SIZE = 10_000
_CHECKPOINT_INTERVAL = 100_000


@dataclass(frozen=True)
class ReplayScope:
    """Where a replay reads decisions, and which run's contract governs it.

    ``governing_run_id`` names the run whose contract's auto-applied
    rejections count as cannot-links; ``None`` honors only protected
    operator rejections.
    """

    project_id: uuid.UUID
    tenant_id: uuid.UUID | None
    governing_run_id: uuid.UUID | None

    @classmethod
    def of_decision(cls, decision: EntityResolutionDecision) -> ReplayScope:
        return cls(
            project_id=decision.project_id,
            tenant_id=decision.tenant_id,
            governing_run_id=decision.resolution_run_id,
        )


def branch_visible_decisions[S: Select[Any]](statement: S) -> S:
    """Read the decisions the selected branch's identity graph is built from.

    A branch's graph is Main's merges plus its own. The ambient select hook
    scopes decisions to the branch's own rows, so a replay on a branch would
    drop every Main merge the branch inherits and orphan the edges into them.
    On Main this is Main's own decisions, as before.
    """

    return statement.where(branch_scope_clause(EntityResolutionDecision)).execution_options(
        include_all_project_branches=True
    )


class _RepairUnionFind:
    def __init__(self) -> None:
        self.parents: dict[int, int] = {}
        self.members: dict[int, set[int]] = {}

    def find(self, entity_id: int) -> int:
        if entity_id not in self.parents:
            self.parents[entity_id] = entity_id
            self.members[entity_id] = {entity_id}
        parent = self.parents[entity_id]
        if parent != entity_id:
            parent = self.find(parent)
            self.parents[entity_id] = parent
        return parent

    def union(self, left_id: int, right_id: int) -> None:
        left_root = self.find(left_id)
        right_root = self.find(right_id)
        if left_root == right_root:
            return
        if len(self.members[left_root]) < len(self.members[right_root]):
            left_root, right_root = right_root, left_root
        self.parents[right_root] = left_root
        self.members[left_root].update(self.members.pop(right_root))


def replayable_decision_ids(
    session: Session,
    *,
    scope: ReplayScope,
    source_decision_ids: list[uuid.UUID],
    checkpoint: Callable[[], None] | None = None,
    previous_revision_id: uuid.UUID | None = None,
) -> tuple[list[uuid.UUID], list[uuid.UUID]]:
    """Retain the strongest accepted graph that honors operator cannot-links."""

    if not source_decision_ids:
        return [], []
    entity_indexes = _accepted_entity_indexes(
        session,
        scope=scope,
        source_decision_ids=source_decision_ids,
        checkpoint=checkpoint,
    )
    seed_pairs: list[tuple[int, int]] = []
    if previous_revision_id is not None:
        entity_indexes, seed_pairs = _seed_parent_component_indexes(
            session,
            previous_revision_id=previous_revision_id,
            entity_indexes=entity_indexes,
            checkpoint=checkpoint,
        )
    forbidden = _cannot_link_adjacency(
        session,
        scope=scope,
        entity_indexes=entity_indexes,
        checkpoint=checkpoint,
        restrict_to_indexed=previous_revision_id is not None,
    )

    union = _RepairUnionFind()
    for left_index, right_index in seed_pairs:
        union.union(left_index, right_index)
    retained: list[uuid.UUID] = []
    blocked: list[uuid.UUID] = []
    for offset, row in enumerate(
        _accepted_rows(
            session,
            scope=scope,
            source_decision_ids=source_decision_ids,
            ordered=True,
        ),
        start=1,
    ):
        decision_id, left_id, right_id = row
        _checkpoint(checkpoint, offset)
        if left_id is None or right_id is None:
            blocked.append(decision_id)
            continue
        left_index = entity_indexes[left_id]
        right_index = entity_indexes[right_id]
        left_root = union.find(left_index)
        right_root = union.find(right_index)
        if left_root != right_root:
            left_members = union.members[left_root]
            right_members = union.members[right_root]
            if _violates_cannot_link(
                left_members=left_members,
                right_members=right_members,
                forbidden=forbidden,
            ):
                blocked.append(decision_id)
                continue
            union.union(left_root, right_root)
        retained.append(decision_id)
    return retained, blocked


def _accepted_entity_indexes(
    session: Session,
    *,
    scope: ReplayScope,
    source_decision_ids: list[uuid.UUID],
    checkpoint: Callable[[], None] | None,
) -> dict[uuid.UUID, int]:
    indexes: dict[uuid.UUID, int] = {}
    for offset, row in enumerate(
        _accepted_rows(
            session,
            scope=scope,
            source_decision_ids=source_decision_ids,
            ordered=False,
        ),
        start=1,
    ):
        _, left_id, right_id = row
        if left_id is not None and left_id not in indexes:
            indexes[left_id] = len(indexes)
        if right_id is not None and right_id not in indexes:
            indexes[right_id] = len(indexes)
        _checkpoint(checkpoint, offset)
    if len(indexes) >= 2**32:
        raise ValueError("repair replay cannot index more than 2^32 entities")
    return indexes


def _accepted_rows(
    session: Session,
    *,
    scope: ReplayScope,
    source_decision_ids: list[uuid.UUID],
    ordered: bool,
) -> Iterator[tuple[uuid.UUID, uuid.UUID | None, uuid.UUID | None]]:
    left_id = func.coalesce(
        EntityResolutionDecision.source_entity_id,
        EntityResolutionDecision.winner_entity_id,
    )
    right_id = func.coalesce(
        EntityResolutionDecision.candidate_entity_id,
        EntityResolutionDecision.retired_entity_id,
    )
    statement = (
        select(EntityResolutionDecision.id, left_id, right_id)
        .where(col(EntityResolutionDecision.id).in_(source_decision_ids))
        .where(col(EntityResolutionDecision.project_id) == scope.project_id)
        .where(col(EntityResolutionDecision.status) == RESOLUTION_DECISION_ACCEPTED)
    )
    if ordered:
        statement = statement.order_by(
            func.coalesce(EntityResolutionDecision.predicted_confidence, 0.0).desc(),
            col(EntityResolutionDecision.id),
        )
    if scope.tenant_id is None:
        statement = statement.where(col(EntityResolutionDecision.tenant_id).is_(None))
    else:
        statement = statement.where(col(EntityResolutionDecision.tenant_id) == scope.tenant_id)
    # The ids are already the branch-visible set; let Main's rows through.
    yield from session.exec(
        statement.execution_options(include_all_project_branches=True, yield_per=_REPLAY_FETCH_SIZE)
    )


def _seed_parent_component_indexes(
    session: Session,
    *,
    previous_revision_id: uuid.UUID,
    entity_indexes: dict[uuid.UUID, int],
    checkpoint: Callable[[], None] | None,
) -> tuple[dict[uuid.UUID, int], list[tuple[int, int]]]:
    """Union already-merged parent components before scoring new edges."""

    if not entity_indexes:
        return entity_indexes, []
    rows = session.execute(
        text(
            f"""
            WITH RECURSIVE
            {
                effective_revision_membership_cte(
                    revision_param="previous_revision_id",
                    include_self_overrides=False,
                )
            },
            touched AS (
                SELECT DISTINCT membership.canonical_entity_id
                FROM effective_revision_memberships membership
                WHERE membership.member_entity_id IN :entity_ids
                   OR membership.canonical_entity_id IN :entity_ids
            )
            SELECT membership.canonical_entity_id, membership.member_entity_id
            FROM effective_revision_memberships membership
            JOIN touched ON touched.canonical_entity_id = membership.canonical_entity_id
            """
        ).bindparams(bindparam("entity_ids", expanding=True)),
        {
            "previous_revision_id": previous_revision_id,
            "entity_ids": list(entity_indexes),
        },
    ).all()
    seed_pairs: list[tuple[int, int]] = []
    for offset, row in enumerate(rows, start=1):
        canonical_id, member_id = row
        _checkpoint(checkpoint, offset)
        if canonical_id is None or member_id is None:
            continue
        if canonical_id not in entity_indexes:
            entity_indexes[canonical_id] = len(entity_indexes)
        if member_id not in entity_indexes:
            entity_indexes[member_id] = len(entity_indexes)
        seed_pairs.append((entity_indexes[canonical_id], entity_indexes[member_id]))
    return entity_indexes, seed_pairs


def _cannot_link_adjacency(
    session: Session,
    *,
    scope: ReplayScope,
    entity_indexes: dict[uuid.UUID, int],
    checkpoint: Callable[[], None] | None,
    restrict_to_indexed: bool = False,
) -> list[array[Any] | None]:
    source_run = (
        session.get(EntityResolutionRun, scope.governing_run_id)
        if scope.governing_run_id is not None
        else None
    )
    governing_contract_id = source_run.contract_id if source_run is not None else None
    protected_stmt = (
        select(
            EntityResolutionDecision.source_entity_id,
            EntityResolutionDecision.candidate_entity_id,
        )
        .distinct()
        .outerjoin(
            EntityResolutionRun,
            col(EntityResolutionRun.id) == col(EntityResolutionDecision.resolution_run_id),
        )
        .where(col(EntityResolutionDecision.project_id) == scope.project_id)
        .where(col(EntityResolutionDecision.status) == RESOLUTION_DECISION_REJECTED)
        .where(
            or_(
                and_(
                    col(EntityResolutionDecision.protected).is_(True),
                    col(EntityResolutionDecision.resolution_disposition).is_distinct_from(
                        "auto_applied"
                    ),
                ),
                and_(
                    col(EntityResolutionDecision.resolution_disposition) == "auto_applied",
                    col(EntityResolutionRun.contract_id) == governing_contract_id,
                ),
            )
        )
        .where(col(EntityResolutionDecision.source_entity_id).is_not(None))
        .where(col(EntityResolutionDecision.candidate_entity_id).is_not(None))
        .where(
            col(EntityResolutionDecision.source_entity_id)
            != col(EntityResolutionDecision.candidate_entity_id)
        )
    )
    if scope.tenant_id is None:
        protected_stmt = protected_stmt.where(col(EntityResolutionDecision.tenant_id).is_(None))
    else:
        protected_stmt = protected_stmt.where(
            col(EntityResolutionDecision.tenant_id) == scope.tenant_id
        )
    if restrict_to_indexed and entity_indexes:
        indexed_ids = list(entity_indexes)
        protected_stmt = protected_stmt.where(
            or_(
                col(EntityResolutionDecision.source_entity_id).in_(indexed_ids),
                col(EntityResolutionDecision.candidate_entity_id).in_(indexed_ids),
            )
        )
    forbidden: list[array[Any] | None] = [None] * len(entity_indexes)
    rows = session.exec(
        branch_visible_decisions(protected_stmt).execution_options(yield_per=_REPLAY_FETCH_SIZE)
    )
    for offset, row in enumerate(rows, start=1):
        left_id, right_id = row
        _checkpoint(checkpoint, offset)
        if left_id is None or right_id is None:
            continue
        left_index = entity_indexes.get(left_id)
        right_index = entity_indexes.get(right_id)
        if left_index is None or right_index is None:
            continue
        left_links = forbidden[left_index]
        if left_links is None:
            left_links = forbidden[left_index] = array("I")
        left_links.append(right_index)
        right_links = forbidden[right_index]
        if right_links is None:
            right_links = forbidden[right_index] = array("I")
        right_links.append(left_index)
    return forbidden


def _violates_cannot_link(
    *,
    left_members: set[int],
    right_members: set[int],
    forbidden: list[array[Any] | None],
) -> bool:
    smaller, larger = (
        (left_members, right_members)
        if len(left_members) <= len(right_members)
        else (right_members, left_members)
    )
    return any(
        neighbor in larger
        for member_index in smaller
        for neighbor in (forbidden[member_index] or ())
    )


def _checkpoint(checkpoint: Callable[[], None] | None, offset: int) -> None:
    if checkpoint is not None and offset % _CHECKPOINT_INTERVAL == 0:
        checkpoint()


__all__ = ["replayable_decision_ids"]
