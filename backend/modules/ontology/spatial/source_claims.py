"""Identity reassignment rules for source-addressed spatial claims."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlmodel import Session, col, select

from backend.models.knowledge.site_models import SiteModelVersion, SpatialFrameTransform
from backend.modules.ontology.entity_survivors import members_of
from backend.modules.ontology.projection.contract import (
    REVIEW_STATUS_ACCEPTED,
    REVIEW_STATUS_PROPOSED,
    REVIEW_STATUS_SUPERSEDED,
)


def validate_source_assignments(
    assignments: list[tuple[dict[str, Any] | None, datetime | None, uuid.UUID]],
) -> None:
    assigned: dict[str, uuid.UUID] = {}
    for source_locator, observed_at, entity_id in assignments:
        if source_locator is None or observed_at is None:
            continue
        if observed_at.tzinfo is None or observed_at.utcoffset() is None:
            raise ValueError("spatial observation time must include a timezone")
        key = json.dumps(
            {
                "locator": source_locator,
                "observed_at": observed_at.astimezone(timezone.utc).isoformat(),
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        prior = assigned.setdefault(key, entity_id)
        if prior != entity_id:
            raise ValueError("one spatial source claim cannot resolve to multiple entities")


def supersede_competing_source_claims(
    session: Session,
    *,
    model: SiteModelVersion,
    entity_id: uuid.UUID,
    source_locator: dict[str, Any] | None,
    observed_at: datetime | None,
    write_scope: str,
) -> None:
    if source_locator is None or observed_at is None:
        return
    # A claim stored under an entity merged into ``entity_id`` is the same
    # identity, not a competing one: superseding it would rewrite a stored row
    # that a split must restore unchanged.
    same_identity = {
        entity_id,
        *members_of(session, project_id=model.project_id, canonical_ids=[entity_id]).get(
            entity_id, []
        ),
    }
    candidates = session.exec(
        select(SpatialFrameTransform)
        .where(col(SpatialFrameTransform.site_model_id) == model.id)
        .where(col(SpatialFrameTransform.tenant_id) == model.tenant_id)
        .where(col(SpatialFrameTransform.project_id) == model.project_id)
        .where(col(SpatialFrameTransform.project_branch_id) == model.project_branch_id)
        .where(col(SpatialFrameTransform.write_scope) == write_scope)
        .where(col(SpatialFrameTransform.observed_at) == observed_at)
        .where(col(SpatialFrameTransform.source_locator) == source_locator)
        .where(col(SpatialFrameTransform.child_entity_id).not_in(same_identity))
        .where(
            col(SpatialFrameTransform.review_status).in_(
                {REVIEW_STATUS_ACCEPTED, REVIEW_STATUS_PROPOSED}
            )
        )
    ).all()
    for candidate in candidates:
        candidate.review_status = REVIEW_STATUS_SUPERSEDED
        session.add(candidate)


__all__ = ["supersede_competing_source_claims", "validate_source_assignments"]
