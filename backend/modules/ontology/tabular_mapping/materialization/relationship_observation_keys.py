"""Key membership backed by normalized bundled relationship observations."""

from __future__ import annotations

import uuid
from collections.abc import Iterable

from sqlalchemy import text
from sqlmodel import Session


def observation_keys(
    session: Session,
    *,
    run_id: uuid.UUID,
    generation: uuid.UUID,
    relationship_keys: bool,
    keys: Iterable[str],
) -> set[str]:
    prefix = "bundled:" if relationship_keys else ""
    identifiers = []
    for key in keys:
        if prefix and not key.startswith(prefix):
            continue
        try:
            identifiers.append(uuid.UUID(key.removeprefix(prefix)))
        except ValueError:
            continue
    if not identifiers:
        return set()
    found = session.execute(
        text(
            "SELECT evidence_id "
            "FROM tabular_materialization_run_relationship_observations "
            "WHERE run_id = :run_id AND generation = :generation "
            "AND evidence_id = ANY(:ids)"
        ),
        {"run_id": run_id, "generation": generation, "ids": identifiers},
    ).scalars()
    return {prefix + str(value) for value in found}


def count_relationship_keys(
    session: Session,
    *,
    run_id: uuid.UUID,
    generation: uuid.UUID,
    kind: str,
    is_new: bool | None,
) -> int:
    """Count the distinct compatibility union across old and normalized ledgers."""

    include_observations = is_new is not True
    return int(
        session.execute(
            text(
                "SELECT count(*) FROM ("
                "SELECT key FROM tabular_materialization_run_keys "
                "WHERE run_id = :run_id AND generation = :generation AND kind = :kind "
                "AND (:filter_new = false OR is_new = :is_new) "
                "UNION "
                "SELECT CASE WHEN :relationship_keys THEN 'bundled:' ELSE '' END "
                "|| evidence_id::text "
                "FROM tabular_materialization_run_relationship_observations "
                "WHERE run_id = :run_id AND generation = :generation "
                "AND :include_observations"
                ") AS active_keys"
            ),
            {
                "run_id": run_id,
                "generation": generation,
                "kind": kind,
                "filter_new": is_new is not None,
                "is_new": is_new,
                "relationship_keys": kind == "relationship_key",
                "include_observations": include_observations,
            },
        ).scalar_one()
    )
