"""Apply specialization decisions without reproposing existing graph edges."""

from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_CANDIDATE_SPECIALIZATION,
    EntityResolutionCandidate,
    EntityResolutionRun,
)
from backend.modules.ontology.identity_resolution.outcomes import (
    SPECIALIZATION_OUTCOMES,
    specialization_endpoints,
)
from backend.modules.ontology.identity_resolution.specialization_relationship_import import (
    RELATIONSHIP_PLAN_SCHEMA,
    import_specialization_relationship_plan_rows,
)
from backend.modules.ontology.specialization import SPECIALIZATION_RELATIONSHIP_TYPE
from backend.modules.project_branches.copy_on_write_bulk import visible_rows_for_kind

logger = logging.getLogger(__name__)

EMPTY_SPECIALIZATION_STATS = {
    "specialization_relationships_created": 0,
    "specialization_relationships_existing": 0,
    "specialization_relationship_errors": 0,
}


def apply_specialization_relationships(
    session: Session,
    *,
    run: EntityResolutionRun,
    candidates: list[EntityResolutionCandidate],
    actor_id: uuid.UUID | None,
) -> dict[str, int]:
    rows = _relationship_rows(
        run=run,
        candidates=[
            candidate
            for candidate in candidates
            if candidate.action == RESOLUTION_CANDIDATE_SPECIALIZATION
        ],
    )
    if not rows:
        return dict(EMPTY_SPECIALIZATION_STATS)
    existing_pairs = existing_specialization_pairs(session, run=run, rows=rows)
    rows = [row for row in rows if _row_pair(row) not in existing_pairs]
    if not rows:
        return {
            **dict(EMPTY_SPECIALIZATION_STATS),
            "specialization_relationships_existing": len(existing_pairs),
        }
    result = import_specialization_relationship_plan_rows(
        session,
        rows=rows,
        project_id=run.project_id,
        tenant_id=run.tenant_id,
        actor_id=actor_id,
        apply=True,
        accept=True,
        batch_id=f"resolution_run_{run.id}",
    )
    if result.errors:
        logger.warning(
            "specialization relationship apply for run %s had %d errors: %s",
            run.id,
            len(result.errors),
            result.errors[:5],
        )
    return {
        "specialization_relationships_created": int(result.stats.get("created", 0)),
        "specialization_relationships_existing": len(existing_pairs),
        "specialization_relationship_errors": len(result.errors),
    }


def _relationship_rows(
    *,
    run: EntityResolutionRun,
    candidates: list[EntityResolutionCandidate],
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for candidate in candidates:
        outcome = str((candidate.evidence or {}).get("outcome") or "")
        if outcome not in SPECIALIZATION_OUTCOMES:
            continue
        if candidate.source_entity_id is None or candidate.candidate_entity_id is None:
            continue
        from_id, to_id = specialization_endpoints(
            outcome,
            left_id=candidate.source_entity_id,
            right_id=candidate.candidate_entity_id,
        )
        rows.append(
            {
                "schema": RELATIONSHIP_PLAN_SCHEMA,
                "relationship_type": SPECIALIZATION_RELATIONSHIP_TYPE,
                "from_entity_id": str(from_id),
                "to_entity_id": str(to_id),
                "confidence": float(candidate.score),
                "package_id": f"resolution_run:{run.id}",
                "rationale": str(
                    (candidate.evidence or {}).get("rationale")
                    or candidate.explanation
                    or "specialization"
                ),
                "properties": {},
            }
        )
    return rows


def existing_specialization_pairs(
    session: Session,
    *,
    run: EntityResolutionRun,
    rows: list[dict[str, Any]],
) -> set[tuple[uuid.UUID, uuid.UUID]]:
    pairs = {_row_pair(row) for row in rows}
    existing: set[tuple[uuid.UUID, uuid.UUID]] = set()
    ordered_pairs = sorted(pairs, key=lambda pair: (str(pair[0]), str(pair[1])))
    for offset in range(0, len(ordered_pairs), 2_000):
        chunk = ordered_pairs[offset : offset + 2_000]
        endpoints = visible_rows_for_kind(
            session,
            Entity,
            list({entity_id for pair in chunk for entity_id in pair}),
            resource_kind="entity",
        )
        physical_to_requested: dict[
            tuple[uuid.UUID, uuid.UUID], set[tuple[uuid.UUID, uuid.UUID]]
        ] = {}
        for pair in chunk:
            if pair[0] in endpoints and pair[1] in endpoints:
                physical = (endpoints[pair[0]].id, endpoints[pair[1]].id)
                physical_to_requested.setdefault(physical, set()).add(pair)
        from_ids = {pair[0] for pair in physical_to_requested}
        to_ids = {pair[1] for pair in physical_to_requested}
        if not from_ids or not to_ids:
            continue
        statement = (
            select(EntityRelationship.from_entity_id, EntityRelationship.to_entity_id)
            .where(col(EntityRelationship.project_id) == run.project_id)
            .where(col(EntityRelationship.relationship_type) == SPECIALIZATION_RELATIONSHIP_TYPE)
            .where(col(EntityRelationship.from_entity_id).in_(from_ids))
            .where(col(EntityRelationship.to_entity_id).in_(to_ids))
        )
        if run.tenant_id is None:
            statement = statement.where(col(EntityRelationship.tenant_id).is_(None))
        else:
            statement = statement.where(col(EntityRelationship.tenant_id) == run.tenant_id)
        for result_row in session.exec(statement).all():
            existing.update(physical_to_requested.get((result_row[0], result_row[1]), set()))
    return existing


def _row_pair(row: dict[str, Any]) -> tuple[uuid.UUID, uuid.UUID]:
    return uuid.UUID(row["from_entity_id"]), uuid.UUID(row["to_entity_id"])


__all__ = [
    "EMPTY_SPECIALIZATION_STATS",
    "apply_specialization_relationships",
    "existing_specialization_pairs",
]
