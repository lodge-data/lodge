"""Bounded identity recovery for a rejected large-run resume cursor."""

from __future__ import annotations

import uuid

from sqlmodel import Session, col, select

from backend.models.tables.tabular_materialization_scratch import (
    TabularMaterializationRunEntity,
)


def prior_generation_entity_ids(
    session: Session,
    *,
    run_id: uuid.UUID,
    current_generation: uuid.UUID,
    row_keys: set[str],
) -> dict[str, uuid.UUID]:
    """Resolve one write window from abandoned run generations.

    Invalid-resume cleanup removes the committed prefix contribution rows so
    they cannot survive as duplicate evidence. The old scratch generation is
    retained for the bounded reaper, and is also the durable identity bridge
    that lets the row-zero restart reuse those entities without hydrating the
    entire prefix into Python.
    """

    if not row_keys:
        return {}
    scratch = TabularMaterializationRunEntity
    statement = (
        select(col(scratch.row_key), col(scratch.entity_id))
        .where(
            col(scratch.run_id) == run_id,
            col(scratch.generation) != current_generation,
            col(scratch.row_key).in_(row_keys),
        )
        .distinct(col(scratch.row_key))
        .order_by(col(scratch.row_key), col(scratch.ordinal).desc())
    )
    return {row_key: entity_id for row_key, entity_id in session.execute(statement)}


__all__ = ["prior_generation_entity_ids"]
