"""Transaction-local, bounded reconciliation for direct bundle writers."""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping, Sequence
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_visibility import owned_namespace_ids_sql
from backend.modules.ontology.tabular_mapping.materialization.relationship_bundle_publisher import (
    lock_relationship_bundle_mappings,
    publish_relationship_observation_cursor,
)

_INPUT = "lodge_direct_bundle_input"
_SOURCE = "lodge_direct_bundle_sources"
_FOLD = "lodge_direct_bundle_fold"
_ARRAYS = (
    "relationship_ids",
    "target_entity_ids",
    "evidence_ids",
    "mapping_ordinals",
    "valid_from_values",
    "valid_to_values",
)
_META = (
    "branch_scope_id",
    "bundle_id",
    "tenant_id",
    "project_id",
    "project_branch_id",
    "mapping_id",
    "projection_run_id",
    "relationship_projection_run_id",
    "source_entity_id",
    "row_key",
)


def _stage_inputs(session: Session, values: Sequence[Mapping[str, Any]]) -> None:
    identities: dict[tuple[Any, ...], tuple[Any, ...]] = {}
    for value in values:
        key = tuple(value[column] for column in ("branch_scope_id", "mapping_id", "row_key"))
        identity = tuple(value[column] for column in _META)
        if identities.setdefault(key, identity) != identity:
            raise ValueError("relationship fragments have conflicting source or run identities")
        lengths = {len(value[column]) for column in _ARRAYS}
        if len(lengths) != 1:
            raise ValueError("relationship observation arrays must remain aligned")
    for name in (_FOLD, _SOURCE, _INPUT):
        session.execute(text(f"DROP TABLE IF EXISTS pg_temp.{name}"))
    session.execute(
        text(
            f"CREATE TEMP TABLE {_INPUT} ON COMMIT DROP AS "
            "SELECT * FROM tabular_relationship_bundles WITH NO DATA"
        )
    )
    pending: list[dict[str, Any]] = []
    observations = 0

    def write() -> None:
        nonlocal pending, observations
        if not pending:
            return
        session.execute(
            text(
                f"INSERT INTO {_INPUT} SELECT * FROM jsonb_populate_recordset("
                "NULL::tabular_relationship_bundles, CAST(:payload AS jsonb))"
            ),
            {"payload": json.dumps(pending, default=str, separators=(",", ":"))},
        )
        pending = []
        observations = 0

    for value in values:
        size = len(value["relationship_ids"])
        for start in range(0, max(1, size), 5_000):
            fragment = {**value, "chunk_ordinal": 0}
            for column in _ARRAYS:
                fragment[column] = value[column][start : start + 5_000]
            count = len(fragment["relationship_ids"])
            if pending and (observations + count > 5_000 or len(pending) >= 5_000):
                write()
            pending.append(fragment)
            observations += count
    write()


def persist_direct_relationship_bundles(
    session: Session,
    values: Sequence[Mapping[str, Any]],
) -> int:
    """Merge exact observations within a run; replace them on a new run."""
    if not values:
        return 0
    # The mapping lock precedes even input decoding and staging.
    lock_relationship_bundle_mappings(session, (value["mapping_id"] for value in values))
    by_owner: dict[Any, list[Mapping[str, Any]]] = {}
    for value in values:
        by_owner.setdefault(value["project_branch_id"], []).append(value)
    return sum(
        _persist_owner_bundles(session, owner, owner_values)
        for owner, owner_values in by_owner.items()
    )


def _persist_owner_bundles(
    session: Session,
    owner: uuid.UUID | None,
    values: Sequence[Mapping[str, Any]],
) -> int:
    """One scope's bundles: the namespace set is decided once, not per source row."""
    _stage_inputs(session, values)
    metadata = ", ".join(_META)
    session.execute(
        text(
            f"CREATE TEMP TABLE {_SOURCE} ON COMMIT DROP AS SELECT {metadata}, "
            f"min(created_at) created_at, max(updated_at) updated_at FROM {_INPUT} "
            f"GROUP BY {metadata}"
        )
    )
    session.execute(
        text(f"CREATE UNIQUE INDEX ON {_SOURCE} (branch_scope_id, mapping_id, row_key)")
    )
    # A Main write also folds and trims the bundles of merged member branches:
    # they are Main's, and the adoption triggers publish into them. The
    # namespace set implies the label (ck_tabular_relationship_bundle_branch_scope).
    params = {"owner_branch_id": owner}
    source_join = (
        "existing.branch_scope_id = ANY("
        f"{owned_namespace_ids_sql(owner, param='owner_branch_id')}) "
        "AND existing.mapping_id = source.mapping_id "
        "AND existing.row_key = source.row_key "
        "AND existing.tenant_id IS NOT DISTINCT FROM source.tenant_id "
        "AND existing.project_id = source.project_id"
    )
    arrays = ", ".join(_ARRAYS)
    existing_arrays = ", ".join(f"existing.{column}" for column in _ARRAYS)
    # Scalar grouping can spill to disk; no source row becomes an unbounded array.
    session.execute(
        text(f"""
        CREATE TEMP TABLE {_FOLD} ON COMMIT DROP AS
        WITH input_bundles AS (
            SELECT branch_scope_id, mapping_id, row_key, {arrays} FROM {_INPUT}
            UNION ALL
            SELECT source.branch_scope_id, existing.mapping_id, existing.row_key,
                   {existing_arrays}
            FROM tabular_relationship_bundles existing
            JOIN {_SOURCE} source ON {source_join}
             AND existing.source_entity_id = source.source_entity_id
             AND existing.relationship_projection_run_id = source.relationship_projection_run_id
        )
        SELECT bundle.branch_scope_id, bundle.mapping_id, bundle.row_key,
               observation.relationship_id, observation.target_entity_id,
               observation.evidence_id, observation.mapping_ordinal,
               min(observation.valid_from) valid_from, max(observation.valid_to) valid_to
        FROM input_bundles bundle
        CROSS JOIN LATERAL unnest(
            bundle.relationship_ids, bundle.target_entity_ids, bundle.evidence_ids,
            bundle.mapping_ordinals, bundle.valid_from_values, bundle.valid_to_values
        ) observation(relationship_id, target_entity_id, evidence_id, mapping_ordinal,
                      valid_from, valid_to)
        GROUP BY bundle.branch_scope_id, bundle.mapping_id, bundle.row_key,
                 relationship_id, target_entity_id, evidence_id, mapping_ordinal
    """),
        params,
    )
    cursor = session.execute(
        text(f"""
        SELECT source.*, folded.relationship_id, folded.target_entity_id,
               folded.evidence_id, folded.mapping_ordinal, folded.valid_from, folded.valid_to
        FROM {_FOLD} folded JOIN {_SOURCE} source
          USING (branch_scope_id, mapping_id, row_key)
        ORDER BY source.branch_scope_id, source.mapping_id, source.row_key,
                 folded.mapping_ordinal, folded.relationship_id,
                 folded.target_entity_id, folded.evidence_id
    """).execution_options(stream_results=True, max_row_buffer=5_000)
    )
    publish_relationship_observation_cursor(session, cursor, lambda _: None)
    session.execute(
        text(f"""
        DELETE FROM tabular_relationship_bundles existing
        USING {_SOURCE} source LEFT JOIN (
            SELECT branch_scope_id, mapping_id, row_key, count(*) observation_count
            FROM {_FOLD} GROUP BY branch_scope_id, mapping_id, row_key
        ) counts USING (branch_scope_id, mapping_id, row_key)
        WHERE {source_join}
          AND existing.chunk_ordinal >= coalesce((counts.observation_count + 4999) / 5000, 0)
    """),
        params,
    )
    return len(values)
