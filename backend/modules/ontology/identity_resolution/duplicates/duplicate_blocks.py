"""Shared duplicate-identifier diagnostics for ontology resolution audits."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from time import perf_counter
from typing import Any

from sqlalchemy import text
from sqlmodel import Session, col, select

import backend.modules.ontology.scale_probe.diagnostics as scale_probe_diagnostics
from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.models.projects.projects import Project
from backend.modules.ontology.asset_contracts.types import (
    ENTITY_RESOLUTION_CONTRACT_WILDCARD,
)
from backend.modules.ontology.e2e_path_audit.identifiers.scope import (
    IDENTIFIER_CLAIM_SCOPE_TABLE,
    stage_identifier_claims_if_writable,
)
from backend.modules.ontology.e2e_path_audit.shared import base_params, tenant_predicate_sql
from backend.modules.ontology.identity_resolution.composite_keys.composite_key_metrics import (
    composite_key_coverage_stats,
)
from backend.modules.ontology.identity_resolution.duplicates.duplicate_block_samples import (
    cannot_link_conflict_samples_by_group,
)


def active_contract_lookup(
    session: Session,
    project: Project,
) -> dict[str, EntityResolutionContract]:
    stmt = (
        select(EntityResolutionContract)
        .where(col(EntityResolutionContract.project_id) == project.id)
        .where(col(EntityResolutionContract.enabled).is_(True))
        .order_by(
            col(EntityResolutionContract.entity_type_name),
            col(EntityResolutionContract.version).desc(),
            col(EntityResolutionContract.id),
        )
    )
    if project.tenant_id is None:
        stmt = stmt.where(col(EntityResolutionContract.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(EntityResolutionContract.tenant_id) == project.tenant_id)
    contracts: dict[str, EntityResolutionContract] = {}
    for contract in session.exec(stmt):
        contracts.setdefault(contract.entity_type_name, contract)
    return contracts


def duplicate_identifier_blocks(
    session: Session,
    project: Project,
    *,
    contract_lookup: dict[str, EntityResolutionContract] | None = None,
    stage_timings_sec: dict[str, float] | None = None,
) -> list[dict[str, Any]]:
    contracts = (
        contract_lookup if contract_lookup is not None else active_contract_lookup(session, project)
    )
    staged_identifier_claims = _timed(
        stage_timings_sec,
        "duplicate_identifier_blocks.stage_identifier_claims",
        lambda: stage_identifier_claims_if_writable(session, project),
    )
    raw_rows = _timed(
        stage_timings_sec,
        "duplicate_identifier_blocks.raw_identifier_blocks",
        lambda: _raw_identifier_block_rows(
            session,
            project,
            staged=staged_identifier_claims,
        ),
    )
    contracts = _expand_wildcard_contract(contracts, rows=raw_rows)
    entity_counts_by_type = _timed(
        stage_timings_sec,
        "duplicate_identifier_blocks.active_entity_counts_by_type",
        lambda: _active_entity_counts_by_type(session, project),
    )
    composite_key_stats_by_type = _timed(
        stage_timings_sec,
        "duplicate_identifier_blocks.composite_key_stats",
        lambda: _composite_key_stats_for_duplicate_rows(
            session,
            project,
            rows=raw_rows,
            contract_lookup=contracts,
            entity_counts_by_type=entity_counts_by_type,
        ),
    )
    cannot_link_counts = _timed(
        stage_timings_sec,
        "duplicate_identifier_blocks.cannot_link_counts",
        lambda: scale_probe_diagnostics.latest_cannot_link_counts_by_type(
            session,
            project,
        ),
    )
    protected_cannot_link_counts = _timed(
        stage_timings_sec,
        "duplicate_identifier_blocks.protected_cannot_link_counts",
        lambda: _protected_cannot_link_counts_by_type(session, project),
    )
    cannot_link_samples = _timed(
        stage_timings_sec,
        "duplicate_identifier_blocks.cannot_link_conflict_samples",
        lambda: cannot_link_conflict_samples_by_group(
            session,
            project,
            rows=raw_rows,
        ),
    )
    return _timed(
        stage_timings_sec,
        "duplicate_identifier_blocks.risk_annotation",
        lambda: [
            scale_probe_diagnostics.with_identifier_resolution_risk(
                {
                    "namespace": row[0],
                    "entity_type": row[1],
                    "duplicate_blocks": int(row[2]),
                    "duplicate_entities": int(row[3] or 0),
                    "largest_block": int(row[4] or 0),
                    "cannot_link_duplicate_blocks": int(row[5] or 0),
                    "cannot_link_pairs": int(row[6] or 0),
                    "protected_cannot_link_decisions": protected_cannot_link_counts.get(
                        str(row[1]),
                        0,
                    ),
                    "cannot_link_conflict_samples": cannot_link_samples.get(
                        (str(row[0]), str(row[1])),
                        [],
                    ),
                },
                contract_lookup=contracts,
                cannot_link_counts_by_type=cannot_link_counts,
                composite_key_stats_by_type=composite_key_stats_by_type,
            )
            for row in raw_rows
        ],
    )


def _expand_wildcard_contract(
    contracts: dict[str, EntityResolutionContract],
    *,
    rows: Sequence[Any],
) -> dict[str, EntityResolutionContract]:
    """Map the wildcard ('*') contract onto the concrete types it governs.

    Composite-key stats and risk annotation look contracts up by the
    duplicate block's concrete entity type; without the expansion a
    wildcard-governed project reads every block as uncontracted.
    """

    wildcard = contracts.get(ENTITY_RESOLUTION_CONTRACT_WILDCARD)
    if wildcard is None:
        return contracts
    expanded = dict(contracts)
    for row in rows:
        expanded.setdefault(str(row[1]), wildcard)
    return expanded


def _timed(
    stage_timings_sec: dict[str, float] | None,
    stage_name: str,
    callback: Callable[[], Any],
) -> Any:
    started_at = perf_counter()
    try:
        return callback()
    finally:
        if stage_timings_sec is not None:
            stage_timings_sec[stage_name] = round(perf_counter() - started_at, 6)


def _raw_identifier_block_rows(
    session: Session,
    project: Project,
    *,
    staged: bool,
) -> list[Any]:
    return list(
        session.execute(
            text(_raw_identifier_block_sql(staged=staged)),
            base_params(project),
        ).all()
    )


def _raw_identifier_block_sql(*, staged: bool) -> str:
    if staged:
        claim_source = f"""
            SELECT
                namespace_name,
                entity_type_name,
                normalized_value,
                entity_id
            FROM {IDENTIFIER_CLAIM_SCOPE_TABLE}
            WHERE entity_bound
              AND NOT entity_archived
              AND NOT revision_covered
              AND entity_id IS NOT NULL
        """
        left_claim_join = f"""
            JOIN {IDENTIFIER_CLAIM_SCOPE_TABLE} left_claim
              ON left_claim.entity_id = d.source_entity_id
             AND (d.entity_type_name = '*'
                  OR left_claim.entity_type_name = d.entity_type_name)
             AND left_claim.namespace_name = d.namespace_name
             AND left_claim.normalized_value = d.normalized_value
             AND left_claim.entity_bound
             AND NOT left_claim.entity_archived
             AND NOT left_claim.revision_covered
        """
        right_claim_join = f"""
            JOIN {IDENTIFIER_CLAIM_SCOPE_TABLE} right_claim
              ON right_claim.entity_id = d.candidate_entity_id
             AND (d.entity_type_name = '*'
                  OR right_claim.entity_type_name = d.entity_type_name)
             AND right_claim.namespace_name = d.namespace_name
             AND right_claim.normalized_value = d.normalized_value
             AND right_claim.entity_bound
             AND NOT right_claim.entity_archived
             AND NOT right_claim.revision_covered
        """
        entity_joins = ""
    else:
        claim_source = f"""
            SELECT
                c.namespace_name,
                c.entity_type_name,
                c.normalized_value,
                c.entity_id
            FROM entity_identifier_claims c
            JOIN entities e ON e.id = c.entity_id
            WHERE c.project_id = :project_id
              AND {tenant_predicate_sql("c")}
              AND e.project_id = c.project_id
              AND (
                (e.tenant_id IS NULL AND c.tenant_id IS NULL)
                OR e.tenant_id = c.tenant_id
              )
              AND c.revoked_at IS NULL
              AND e.archived_at IS NULL
              AND c.entity_id IS NOT NULL
        """
        left_claim_join = f"""
            JOIN entity_identifier_claims left_claim
              ON left_claim.project_id = :project_id
             AND {tenant_predicate_sql("left_claim")}
             AND left_claim.entity_id = d.source_entity_id
             AND (d.entity_type_name = '*'
                  OR left_claim.entity_type_name = d.entity_type_name)
             AND left_claim.namespace_name = d.namespace_name
             AND left_claim.normalized_value = d.normalized_value
             AND left_claim.revoked_at IS NULL
        """
        right_claim_join = f"""
            JOIN entity_identifier_claims right_claim
              ON right_claim.project_id = :project_id
             AND {tenant_predicate_sql("right_claim")}
             AND right_claim.entity_id = d.candidate_entity_id
             AND (d.entity_type_name = '*'
                  OR right_claim.entity_type_name = d.entity_type_name)
             AND right_claim.namespace_name = d.namespace_name
             AND right_claim.normalized_value = d.normalized_value
             AND right_claim.revoked_at IS NULL
        """
        entity_joins = f"""
            JOIN entities left_entity
              ON left_entity.id = d.source_entity_id
             AND left_entity.project_id = :project_id
             AND {tenant_predicate_sql("left_entity")}
             AND left_entity.archived_at IS NULL
            JOIN entities right_entity
              ON right_entity.id = d.candidate_entity_id
             AND right_entity.project_id = :project_id
             AND {tenant_predicate_sql("right_entity")}
             AND right_entity.archived_at IS NULL
        """
    return f"""
        WITH claim_entities AS (
            SELECT
                claim_source.namespace_name,
                claim_source.entity_type_name,
                claim_source.normalized_value,
                count(DISTINCT claim_source.entity_id)::bigint AS entity_count,
                (
                    count(DISTINCT claim_source.entity_id)::bigint
                    * (count(DISTINCT claim_source.entity_id)::bigint - 1)
                    / 2
                ) AS pair_count
            FROM ({claim_source}) claim_source
            GROUP BY
                claim_source.namespace_name,
                claim_source.entity_type_name,
                claim_source.normalized_value
            HAVING count(DISTINCT claim_source.entity_id) > 1
        ),
        cannot_link_decisions AS MATERIALIZED (
            SELECT
                d.entity_type_name,
                d.evidence_label AS namespace_name,
                d.evidence_value AS normalized_value,
                d.source_entity_id,
                d.candidate_entity_id,
                d.pair_key
            FROM entity_resolution_decisions d
            WHERE d.project_id = :project_id
              AND {tenant_predicate_sql("d")}
              AND d.status = 'rejected'
              AND d.protected IS TRUE
              AND d.source_kind IN ('hard_identifier_conflict_block', 'cannot_link')
        ),
        cannot_link_block_pairs AS (
            -- Wildcard-contract decisions carry entity_type_name '*';
            -- coverage is attributed to the concrete block type via the
            -- joined claims (both endpoints must sit in the same block).
            SELECT
                d.namespace_name,
                block.entity_type_name,
                d.normalized_value,
                count(DISTINCT d.pair_key)::bigint AS covered_pair_count
            FROM cannot_link_decisions d
            {left_claim_join}
            {right_claim_join}
            {entity_joins}
            JOIN claim_entities block
              ON block.entity_type_name = left_claim.entity_type_name
             AND block.entity_type_name = right_claim.entity_type_name
             AND block.namespace_name = d.namespace_name
             AND block.normalized_value = d.normalized_value
            GROUP BY d.namespace_name, block.entity_type_name, d.normalized_value
        ),
        duplicate_blocks AS (
            SELECT
                block.namespace_name,
                block.entity_type_name,
                block.entity_count,
                block.pair_count,
                coalesce(covered.covered_pair_count, 0)::bigint
                    AS covered_pair_count,
                (
                    block.pair_count > 0
                    AND coalesce(covered.covered_pair_count, 0) >= block.pair_count
                ) AS cannot_link_covered
            FROM claim_entities block
            LEFT JOIN cannot_link_block_pairs covered
              ON covered.namespace_name = block.namespace_name
             AND covered.entity_type_name = block.entity_type_name
             AND covered.normalized_value = block.normalized_value
        )
        SELECT
            namespace_name,
            entity_type_name,
            count(*)::bigint AS duplicate_blocks,
            sum(entity_count)::bigint AS duplicate_entities,
            max(entity_count)::bigint AS largest_block,
            count(*) FILTER (WHERE cannot_link_covered)::bigint
                AS cannot_link_duplicate_blocks,
            sum(covered_pair_count)::bigint AS cannot_link_pairs
        FROM duplicate_blocks
        GROUP BY namespace_name, entity_type_name
        ORDER BY duplicate_entities DESC, duplicate_blocks DESC
    """


def _composite_key_stats_for_duplicate_rows(
    session: Session,
    project: Project,
    *,
    rows: Sequence[Any],
    contract_lookup: dict[str, EntityResolutionContract],
    entity_counts_by_type: dict[str, int],
) -> dict[str, dict[str, dict[str, Any]]]:
    entity_types = {str(row[1]) for row in rows}
    stats: dict[str, dict[str, dict[str, Any]]] = {}
    for entity_type in sorted(entity_types):
        contract = contract_lookup.get(entity_type)
        if contract is None:
            continue
        item = composite_key_coverage_stats(
            session,
            project=project,
            entity_type=entity_type,
            contract=contract,
            entity_count=entity_counts_by_type.get(entity_type, 0),
            stop_after_clean_key=True,
        )
        if item:
            stats[entity_type] = item
    return stats


def _active_entity_counts_by_type(session: Session, project: Project) -> dict[str, int]:
    rows = session.execute(
        text(
            f"""
            SELECT e.entity_type, count(*)::bigint AS row_count
            FROM entities e
            WHERE e.project_id = :project_id
              AND {tenant_predicate_sql("e")}
              AND e.archived_at IS NULL
            GROUP BY e.entity_type
            """
        ),
        base_params(project),
    ).all()
    return {str(row[0]): int(row[1] or 0) for row in rows}


def _protected_cannot_link_counts_by_type(session: Session, project: Project) -> dict[str, int]:
    rows = session.execute(
        text(
            f"""
            -- Per-type counts group by the joined entity's concrete type:
            -- wildcard-contract decisions are stamped '*', which would
            -- otherwise never line up with claim-derived type rows.
            SELECT
                source_entity.entity_type AS entity_type_name,
                count(DISTINCT d.pair_key)::bigint AS decision_count
            FROM entity_resolution_decisions d
            JOIN entities source_entity
              ON source_entity.id = d.source_entity_id
             AND source_entity.project_id = :project_id
             AND {tenant_predicate_sql("source_entity")}
             AND source_entity.archived_at IS NULL
            JOIN entities candidate_entity
              ON candidate_entity.id = d.candidate_entity_id
             AND candidate_entity.project_id = :project_id
             AND {tenant_predicate_sql("candidate_entity")}
             AND candidate_entity.archived_at IS NULL
            WHERE d.project_id = :project_id
              AND {tenant_predicate_sql("d")}
              AND d.status = 'rejected'
              AND d.protected IS TRUE
              AND d.source_kind IN ('hard_identifier_conflict_block', 'cannot_link')
            GROUP BY source_entity.entity_type
            """
        ),
        base_params(project),
    ).all()
    return {str(row[0]): int(row[1] or 0) for row in rows}


__all__ = [
    "active_contract_lookup",
    "duplicate_identifier_blocks",
]
