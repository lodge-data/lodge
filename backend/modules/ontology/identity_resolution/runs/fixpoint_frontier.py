"""Recover the ANN source frontier for a resumed resolution cycle."""

from __future__ import annotations

import uuid

from sqlalchemy import text
from sqlmodel import Session


def resolution_run_frontier_entity_ids(
    session: Session,
    *,
    run_id: uuid.UUID,
) -> set[uuid.UUID]:
    rows = session.execute(
        text(
            """
            SELECT source_entity_id, candidate_entity_id
            FROM entity_resolution_decisions
            WHERE resolution_run_id = :run_id
              AND source_entity_id IS NOT NULL
              AND candidate_entity_id IS NOT NULL
            """
        ),
        {"run_id": run_id},
    )
    return {
        entity_id
        for row in rows
        for entity_id in (row.source_entity_id, row.candidate_entity_id)
        if entity_id is not None
    }


__all__ = ["resolution_run_frontier_entity_ids"]
