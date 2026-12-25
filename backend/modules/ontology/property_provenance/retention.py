"""Retention helpers for high-cardinality ontology property provenance."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import text
from sqlmodel import Session


@dataclass(frozen=True)
class PropertyProvenancePruneResult:
    candidate_rows: int
    rows_pruned: int
    batches: int
    dry_run: bool


def prune_tabular_property_provenance_for_compact_contracts(
    session: Session,
    *,
    tenant_id: uuid.UUID | None = None,
    project_id: uuid.UUID | None = None,
    dry_run: bool = False,
    batch_size: int = 100_000,
    max_batches: int | None = None,
) -> PropertyProvenancePruneResult:
    """Delete tabular per-property provenance for compactable contract types.

    For disabled or source-composite deterministic row/fact/edge-like entity
    types, row-level tabular contributions are the evidence trail. Per-property
    provenance rows are a derived read model and dominate storage at large
    scale.
    """

    normalized_batch_size = max(1, int(batch_size))
    params = {
        "tenant_id": tenant_id,
        "tenant_filter_enabled": tenant_id is not None,
        "project_id": project_id,
        "project_filter_enabled": project_id is not None,
        "batch_size": normalized_batch_size,
    }
    counts = session.execute(text(_COMPACT_CONTRACT_TABULAR_PROVENANCE_COUNT_SQL), params).one()
    candidate_rows = int(counts.candidate_rows or 0)
    if dry_run or candidate_rows == 0:
        return PropertyProvenancePruneResult(
            candidate_rows=candidate_rows,
            rows_pruned=0,
            batches=0,
            dry_run=dry_run,
        )
    rows_pruned = 0
    batches = 0
    while max_batches is None or batches < max_batches:
        pruned = session.execute(
            text(_COMPACT_CONTRACT_TABULAR_PROVENANCE_DELETE_SQL),
            params,
        ).one()
        batch_rows = int(pruned.rows_pruned or 0)
        if batch_rows == 0:
            break
        rows_pruned += batch_rows
        batches += 1
        if batch_rows < normalized_batch_size:
            break
    return PropertyProvenancePruneResult(
        candidate_rows=candidate_rows,
        rows_pruned=rows_pruned,
        batches=batches,
        dry_run=False,
    )


def prune_tabular_property_provenance_for_disabled_contracts(
    session: Session,
    *,
    tenant_id: uuid.UUID | None = None,
    project_id: uuid.UUID | None = None,
    dry_run: bool = False,
    batch_size: int = 100_000,
    max_batches: int | None = None,
) -> PropertyProvenancePruneResult:
    """Compatibility wrapper for contract-compact provenance retention."""

    return prune_tabular_property_provenance_for_compact_contracts(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        dry_run=dry_run,
        batch_size=batch_size,
        max_batches=max_batches,
    )


_COMPACT_CONTRACTS_SQL = """
    WITH ranked_contracts AS (
        SELECT
            contract.tenant_id,
            contract.project_id,
            contract.entity_type_name,
            contract.strategy,
            contract.composite_key_config,
            row_number() OVER (
                PARTITION BY
                    contract.tenant_id,
                    contract.project_id,
                    contract.entity_type_name
                ORDER BY contract.version DESC, contract.id DESC
            ) AS row_number
        FROM entity_resolution_contracts contract
        WHERE contract.enabled IS TRUE
          AND contract.project_id IS NOT NULL
          AND (:project_filter_enabled IS FALSE OR contract.project_id = :project_id)
          AND (
            :tenant_filter_enabled IS FALSE
            OR (
                (:tenant_id IS NULL AND contract.tenant_id IS NULL)
                OR contract.tenant_id = :tenant_id
            )
          )
    ),
    compact_contracts AS (
        SELECT tenant_id, project_id, entity_type_name
        FROM ranked_contracts
        WHERE row_number = 1
          AND (
            strategy = 'disabled'
            OR (
                strategy = 'deterministic_only'
                AND jsonb_path_exists(
                    composite_key_config,
                    '$.keys[*] ? (@.role == "entity_unique" && @.source.kind == "tabular_mapping")'
                )
            )
          )
    )
"""

_CANDIDATE_ROWS_SQL = """
    candidate_rows AS (
        SELECT provenance.id
        FROM ontology_property_provenance provenance
        JOIN entities entity ON entity.id = provenance.entity_id
        JOIN compact_contracts contract
          ON contract.project_id = entity.project_id
         AND contract.entity_type_name = entity.entity_type
         AND (
            (contract.tenant_id IS NULL AND entity.tenant_id IS NULL)
            OR contract.tenant_id = entity.tenant_id
         )
        WHERE provenance.target_kind = 'entity_property'
          AND provenance.source_kind = 'datatable'
          AND (:project_filter_enabled IS FALSE OR provenance.project_id = :project_id)
          AND (
            :tenant_filter_enabled IS FALSE
            OR (
                (:tenant_id IS NULL AND provenance.tenant_id IS NULL)
                OR provenance.tenant_id = :tenant_id
            )
          )
"""

_COMPACT_CONTRACT_TABULAR_PROVENANCE_COUNT_SQL = (
    _COMPACT_CONTRACTS_SQL
    + ",\n"
    + _CANDIDATE_ROWS_SQL
    + """
    )
    SELECT count(*)::bigint AS candidate_rows
    FROM candidate_rows
    """
)

_COMPACT_CONTRACT_TABULAR_PROVENANCE_DELETE_SQL = (
    _COMPACT_CONTRACTS_SQL
    + ",\n"
    + _CANDIDATE_ROWS_SQL
    + """
        ORDER BY provenance.id
        LIMIT :batch_size
    ),
    deleted AS (
        DELETE FROM ontology_property_provenance provenance
        USING candidate_rows
        WHERE provenance.id = candidate_rows.id
        RETURNING 1
    )
    SELECT count(*)::bigint AS rows_pruned
    FROM deleted
    """
)


__all__ = [
    "PropertyProvenancePruneResult",
    "prune_tabular_property_provenance_for_compact_contracts",
    "prune_tabular_property_provenance_for_disabled_contracts",
]
