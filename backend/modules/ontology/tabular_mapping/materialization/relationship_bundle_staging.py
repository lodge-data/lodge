"""Run-scoped external-memory accumulation for relationship bundles."""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping, Sequence
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.modules.ontology.tabular_mapping.materialization.relationship_bundle_publisher import (
    finalize_relationship_bundle_observations,
)

_SCRATCH = "tabular_materialization_run_relationship_observations"


def _merged_interval_sql(column: str) -> str:
    bound = "LEAST" if column == "valid_from" else "GREATEST"
    return (
        "CASE "
        f"WHEN EXCLUDED.valid_from IS NULL AND EXCLUDED.valid_to IS NULL THEN {_SCRATCH}.{column} "
        f"WHEN {_SCRATCH}.valid_from IS NULL AND {_SCRATCH}.valid_to IS NULL "
        f"THEN EXCLUDED.{column} "
        f"WHEN {_SCRATCH}.{column} IS NULL THEN EXCLUDED.{column} "
        f"WHEN EXCLUDED.{column} IS NULL THEN {_SCRATCH}.{column} "
        f"ELSE {bound}(EXCLUDED.{column}, {_SCRATCH}.{column}) END"
    )


def stage_relationship_bundle_observations(
    session: Session,
    values: Sequence[Mapping[str, Any]],
    *,
    run_id: uuid.UUID,
    generation: uuid.UUID,
) -> int:
    """Merge one bounded drain into the run-scoped observation ledger."""

    if not values:
        return 0
    payload = json.dumps(list(values), default=str, separators=(",", ":"))
    result = session.execute(
        text(
            f"""
            WITH bundles AS MATERIALIZED (
                SELECT * FROM jsonb_populate_recordset(
                    NULL::tabular_relationship_bundles,
                    CAST(:payload AS jsonb)
                )
            ), raw_observations AS (
                SELECT
                    CAST(:run_id AS uuid) AS run_id,
                    CAST(:generation AS uuid) AS generation,
                    bundle.mapping_id,
                    bundle.row_key,
                    bundle.relationship_ids[ordinal] AS relationship_id,
                    bundle.branch_scope_id,
                    bundle.bundle_id,
                    bundle.created_at,
                    bundle.updated_at,
                    bundle.tenant_id,
                    bundle.project_id,
                    bundle.project_branch_id,
                    bundle.projection_run_id,
                    bundle.relationship_projection_run_id,
                    bundle.source_entity_id,
                    bundle.target_entity_ids[ordinal] AS target_entity_id,
                    bundle.evidence_ids[ordinal] AS evidence_id,
                    bundle.mapping_ordinals[ordinal] AS mapping_ordinal,
                    bundle.valid_from_values[ordinal] AS valid_from,
                    bundle.valid_to_values[ordinal] AS valid_to
                FROM bundles bundle
                CROSS JOIN LATERAL generate_subscripts(bundle.relationship_ids, 1) ordinal
            ), observations AS (
                SELECT
                    run_id, generation, mapping_id, row_key, relationship_id,
                    branch_scope_id, bundle_id, min(created_at) AS created_at,
                    max(updated_at) AS updated_at, tenant_id, project_id,
                    project_branch_id, projection_run_id,
                    relationship_projection_run_id, source_entity_id,
                    target_entity_id, evidence_id, mapping_ordinal,
                    min(valid_from) AS valid_from, max(valid_to) AS valid_to
                FROM raw_observations
                GROUP BY run_id, generation, mapping_id, row_key, relationship_id,
                         branch_scope_id, bundle_id, tenant_id, project_id,
                         project_branch_id, projection_run_id,
                         relationship_projection_run_id, source_entity_id,
                         target_entity_id, evidence_id, mapping_ordinal
            )
            INSERT INTO {_SCRATCH} (
                run_id, generation, mapping_id, row_key, relationship_id,
                branch_scope_id, bundle_id, created_at, updated_at, tenant_id,
                project_id, project_branch_id, projection_run_id,
                relationship_projection_run_id, source_entity_id, target_entity_id,
                evidence_id, mapping_ordinal, valid_from, valid_to
            )
            SELECT * FROM observations
            ON CONFLICT (
                run_id, generation, mapping_id, row_key, relationship_id,
                target_entity_id, evidence_id, mapping_ordinal
            )
            DO UPDATE SET
                updated_at = EXCLUDED.updated_at,
                projection_run_id = EXCLUDED.projection_run_id,
                relationship_projection_run_id = EXCLUDED.relationship_projection_run_id,
                source_entity_id = EXCLUDED.source_entity_id,
                valid_from = {_merged_interval_sql("valid_from")},
                valid_to = {_merged_interval_sql("valid_to")}
            """
        ),
        {"payload": payload, "run_id": run_id, "generation": generation},
    )
    return max(getattr(result, "rowcount", 0) or 0, 0)


__all__ = [
    "finalize_relationship_bundle_observations",
    "stage_relationship_bundle_observations",
]
