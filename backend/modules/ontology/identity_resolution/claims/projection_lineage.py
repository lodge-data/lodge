"""Projection lineage safety for identifier-claim backfills."""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session, col, select

from backend.models.knowledge.ontology_projections import OntologyProjectionRun


def valid_projection_run_ids_for_project(
    session: Session,
    *,
    project_id: uuid.UUID,
) -> set[uuid.UUID]:
    return set(
        session.exec(
            select(OntologyProjectionRun.id).where(
                col(OntologyProjectionRun.project_id) == project_id,
            )
        ).all()
    )


def claim_projection_lineage(
    projection_run_id: uuid.UUID | None,
    *,
    valid_projection_run_ids: set[uuid.UUID],
    orphaned_projection_run_ids: set[uuid.UUID],
    metadata: dict[str, Any],
) -> tuple[uuid.UUID | None, dict[str, Any]]:
    """Preserve a missing source-run id without violating the claim FK.

    Legacy entity rows can predate the projection-run foreign key enforced by
    identifier claims. A missing source run must not abort resolution for the
    whole project, and it must not be fabricated. The orphaned id remains in
    audit metadata while the governed foreign key stays unset.
    """

    if projection_run_id is None or projection_run_id in valid_projection_run_ids:
        return projection_run_id, metadata
    orphaned_projection_run_ids.add(projection_run_id)
    return None, {**metadata, "orphaned_projection_run_id": str(projection_run_id)}
