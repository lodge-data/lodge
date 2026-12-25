"""Source-evidence coverage metrics for identity-resolution audits."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.identity_resolution.auditing.source_identity_metrics import (
    source_identity_union_coverage,
)
from backend.modules.ontology.identity_resolution.composite_keys.composite_key_metrics import (
    composite_key_coverage_stats,
)
from backend.modules.ontology.identity_resolution.source_contracts.source_contracts import (
    compile_tabular_source_identity_contract,
)
from backend.modules.ontology.identity_resolution.types import (
    InvalidResolutionContractError,
    entity_unique_identifier_namespaces,
)
from backend.modules.ontology.tabular_mapping.identifiers.claims import (
    compile_tabular_identifier_claim_specs,
)


def activation_config_requires_audit(config: dict[str, Any] | None) -> bool:
    config = dict(config or {})
    return any(
        key in config
        for key in (
            "min_entity_unique_claim_coverage",
            "min_composite_key_coverage",
            "min_source_identity_coverage",
        )
    )


def contract_activation_audit_metrics(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    contract: EntityResolutionContract,
    entity_type_name: str | None = None,
) -> dict[str, Any]:
    """Activation coverage metrics for one contract.

    ``entity_type_name`` overrides the metric scope: the accuracy audit
    walks concrete entity types, and when the governing contract is the
    wildcard ('*') its stamped name would scope zero entities/claims.
    """

    project = session.get(Project, project_id)
    if project is None:
        return {}
    scope_type = entity_type_name or contract.entity_type_name
    entity_count = active_entity_count(session, project, scope_type)
    claim_coverage = claim_coverage_by_namespace(
        session,
        project,
        entity_type=scope_type,
    )
    unique_namespaces = sorted(entity_unique_identifier_namespaces(contract))
    unique_claim_union = claim_union_coverage(
        session,
        project,
        entity_type=scope_type,
        namespaces=unique_namespaces,
    )
    composite_stats = composite_key_coverage_stats(
        session,
        project=project,
        entity_type=scope_type,
        contract=contract,
        entity_count=entity_count,
    )
    source_identity_union = source_identity_union_coverage(
        session,
        project,
        entity_type=scope_type,
        contract=contract,
        namespaces=unique_namespaces,
    )
    max_composite_ratio = max(
        (float(item.get("coverage_ratio") or 0.0) for item in composite_stats.values()),
        default=0.0,
    )
    unique_ratio = _ratio(unique_claim_union, entity_count)
    return {
        "entity_count": entity_count,
        "entity_unique_claim_namespaces": unique_namespaces,
        "entity_unique_claim_coverage_ratio": unique_ratio,
        "entity_unique_claim_covered_entities": unique_claim_union,
        "entity_unique_claim_coverage_by_namespace": {
            namespace: claim_coverage.get(namespace, {}) for namespace in unique_namespaces
        },
        "composite_key_coverage_ratio": max_composite_ratio,
        "composite_keys": composite_stats,
        "source_identity_covered_entities": source_identity_union,
        "source_identity_coverage_ratio": _ratio(source_identity_union, entity_count),
    }


def claim_coverage_by_namespace(
    session: Session,
    project: Project,
    *,
    entity_type: str,
) -> dict[str, dict[str, Any]]:
    rows = session.execute(
        text(
            f"""
            SELECT
                c.namespace_name,
                count(*)::bigint AS claim_count,
                count(DISTINCT c.entity_id)::bigint AS entities_with_claim,
                count(DISTINCT c.normalized_value)::bigint AS distinct_values
            FROM entity_identifier_claims c
            JOIN entities e ON e.id = c.entity_id
            WHERE c.project_id = :project_id
              AND {_tenant_predicate_sql("c")}
              AND c.revoked_at IS NULL
              AND c.entity_id IS NOT NULL
              AND c.entity_type_name = :entity_type
              AND e.project_id = :project_id
              AND e.entity_type = :entity_type
              AND e.archived_at IS NULL
            GROUP BY c.namespace_name
            ORDER BY c.namespace_name ASC
            """
        ),
        {**base_params(project), "entity_type": entity_type},
    ).all()
    entity_count = active_entity_count(session, project, entity_type)
    return {
        str(row.namespace_name): {
            "claim_count": int(row.claim_count or 0),
            "entities_with_claim": int(row.entities_with_claim or 0),
            "distinct_values": int(row.distinct_values or 0),
            "coverage_ratio": _ratio(int(row.entities_with_claim or 0), entity_count),
        }
        for row in rows
    }


def claim_union_coverage(
    session: Session,
    project: Project,
    *,
    entity_type: str,
    namespaces: list[str],
) -> int:
    if not namespaces:
        return 0
    row = session.execute(
        text(
            f"""
            SELECT count(DISTINCT c.entity_id)::bigint AS entity_count
            FROM entity_identifier_claims c
            JOIN entities e ON e.id = c.entity_id
            WHERE c.project_id = :project_id
              AND {_tenant_predicate_sql("c")}
              AND c.revoked_at IS NULL
              AND c.namespace_name = ANY(:namespaces)
              AND c.entity_type_name = :entity_type
              AND e.project_id = :project_id
              AND e.entity_type = :entity_type
              AND e.archived_at IS NULL
            """
        ),
        {**base_params(project), "entity_type": entity_type, "namespaces": namespaces},
    ).one()
    return int(row.entity_count or 0)


def duplicate_identifier_blocks(
    session: Session,
    project: Project,
    *,
    entity_type: str,
) -> dict[str, dict[str, Any]]:
    rows = session.execute(
        text(
            f"""
            WITH claim_entities AS (
                SELECT
                    c.namespace_name,
                    c.normalized_value,
                    count(DISTINCT c.entity_id)::bigint AS entity_count
                FROM entity_identifier_claims c
                JOIN entities e ON e.id = c.entity_id
                WHERE c.project_id = :project_id
                  AND {_tenant_predicate_sql("c")}
                  AND c.revoked_at IS NULL
                  AND c.entity_id IS NOT NULL
                  AND c.entity_type_name = :entity_type
                  AND e.project_id = :project_id
                  AND e.entity_type = :entity_type
                  AND e.archived_at IS NULL
                GROUP BY c.namespace_name, c.normalized_value
                HAVING count(DISTINCT c.entity_id) > 1
            )
            SELECT
                namespace_name,
                count(*)::bigint AS duplicate_blocks,
                sum(entity_count)::bigint AS duplicate_entities,
                max(entity_count)::bigint AS largest_block
            FROM claim_entities
            GROUP BY namespace_name
            ORDER BY namespace_name ASC
            """
        ),
        {**base_params(project), "entity_type": entity_type},
    ).all()
    return {
        str(row.namespace_name): {
            "duplicate_blocks": int(row.duplicate_blocks or 0),
            "duplicate_entities": int(row.duplicate_entities or 0),
            "largest_block": int(row.largest_block or 0),
        }
        for row in rows
    }


def conflicting_claim_entities(
    session: Session,
    project: Project,
    *,
    entity_type: str,
) -> dict[str, dict[str, Any]]:
    rows = session.execute(
        text(
            f"""
            WITH per_entity AS (
                SELECT
                    c.namespace_name,
                    c.entity_id,
                    count(DISTINCT c.normalized_value)::bigint AS value_count
                FROM entity_identifier_claims c
                JOIN entities e ON e.id = c.entity_id
                WHERE c.project_id = :project_id
                  AND {_tenant_predicate_sql("c")}
                  AND c.revoked_at IS NULL
                  AND c.entity_id IS NOT NULL
                  AND c.entity_type_name = :entity_type
                  AND e.project_id = :project_id
                  AND e.entity_type = :entity_type
                  AND e.archived_at IS NULL
                GROUP BY c.namespace_name, c.entity_id
                HAVING count(DISTINCT c.normalized_value) > 1
            )
            SELECT
                namespace_name,
                count(*)::bigint AS entities_with_conflicts,
                max(value_count)::bigint AS largest_value_count
            FROM per_entity
            GROUP BY namespace_name
            ORDER BY namespace_name ASC
            """
        ),
        {**base_params(project), "entity_type": entity_type},
    ).all()
    return {
        str(row.namespace_name): {
            "entities_with_conflicts": int(row.entities_with_conflicts or 0),
            "largest_value_count": int(row.largest_value_count or 0),
        }
        for row in rows
    }


def source_mapping_payloads(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type: str,
    max_mappings: int,
) -> dict[str, Any]:
    stmt = (
        select(TabularOntologyMapping)
        .where(col(TabularOntologyMapping.project_id) == project_id)
        .where(col(TabularOntologyMapping.status) == "active")
        .where(TabularOntologyMapping.mapping_config["entity_type"].astext == entity_type)
        .order_by(col(TabularOntologyMapping.approved_at).asc())
    )
    if tenant_id is None:
        stmt = stmt.where(col(TabularOntologyMapping.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(TabularOntologyMapping.tenant_id) == tenant_id)
    rows = session.exec(stmt).all()
    source_defined = 0
    namespaces: set[str] = set()
    error_count = 0
    mappings: list[dict[str, Any]] = []
    max_mappings = max(0, int(max_mappings))
    for index, mapping in enumerate(rows):
        config = dict(mapping.mapping_config or {})
        error: str | None = None
        specs = []
        compiled = None
        try:
            specs = compile_tabular_identifier_claim_specs(config)
            compiled = compile_tabular_source_identity_contract(
                mapping_config=config,
                mapping_id=mapping.id,
                datatable_id=mapping.datatable_id,
                schema_fingerprint=mapping.schema_fingerprint,
            )
        except InvalidResolutionContractError as exc:
            error = str(exc)
            error_count += 1
        if compiled is not None:
            source_defined += 1
        namespaces.update(spec.namespace_name for spec in specs)
        if index >= max_mappings:
            continue
        mappings.append(
            {
                "id": str(mapping.id),
                "datatable_id": str(mapping.datatable_id),
                "schema_fingerprint": mapping.schema_fingerprint,
                "source_defined": compiled is not None,
                "identifier_claim_namespaces": sorted({spec.namespace_name for spec in specs}),
                "identity_columns": list(config.get("identity_columns") or []),
                "identity_resolution_error": error,
            }
        )
    return {
        "active_mapping_count": len(rows),
        "source_defined_mapping_count": source_defined,
        "invalid_source_definition_count": error_count,
        "expected_identifier_namespaces": sorted(namespaces),
        "mappings": mappings,
        "mapping_sample_size": len(mappings),
        "mappings_truncated": max(len(rows) - len(mappings), 0),
    }


def active_contract(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str,
) -> EntityResolutionContract | None:
    """The enabled contract governing one entity type.

    An exact-name contract wins; otherwise the wildcard ('*') contract
    governs every type (mirrors the resolution dispatch fallback), so
    wildcard-governed projects do not audit as contract-less.
    """

    candidate_names = [entity_type_name] if entity_type_name == "*" else [entity_type_name, "*"]
    for candidate_name in candidate_names:
        stmt = (
            select(EntityResolutionContract)
            .where(col(EntityResolutionContract.project_id) == project_id)
            .where(col(EntityResolutionContract.entity_type_name) == candidate_name)
            .where(col(EntityResolutionContract.enabled).is_(True))
            .order_by(
                col(EntityResolutionContract.version).desc(),
                col(EntityResolutionContract.id),
            )
        )
        if tenant_id is None:
            stmt = stmt.where(col(EntityResolutionContract.tenant_id).is_(None))
        else:
            stmt = stmt.where(col(EntityResolutionContract.tenant_id) == tenant_id)
        contract = session.exec(stmt.limit(1)).one_or_none()
        if contract is not None:
            return contract
    return None


def active_entity_type_names(session: Session, project: Project) -> list[str]:
    return [str(row["entity_type"]) for row in active_entity_types(session, project)]


def active_entity_types(session: Session, project: Project) -> list[dict[str, Any]]:
    rows = session.execute(
        text(
            f"""
            SELECT e.entity_type, count(*)::bigint AS row_count
            FROM entities e
            WHERE e.project_id = :project_id
              AND {_tenant_predicate_sql("e")}
              AND e.archived_at IS NULL
            GROUP BY e.entity_type
            ORDER BY row_count DESC, e.entity_type ASC
            """
        ),
        base_params(project),
    ).all()
    return [{"entity_type": row.entity_type, "count": int(row.row_count)} for row in rows]


def active_entity_count(session: Session, project: Project, entity_type: str) -> int:
    row = session.execute(
        text(
            f"""
            SELECT count(*)::bigint AS row_count
            FROM entities e
            WHERE e.project_id = :project_id
              AND {_tenant_predicate_sql("e")}
              AND e.entity_type = :entity_type
              AND e.archived_at IS NULL
            """
        ),
        {**base_params(project), "entity_type": entity_type},
    ).one()
    return int(row.row_count or 0)


def _ratio(numerator: int, denominator: int) -> float:
    if denominator <= 0:
        return 0.0
    return round(numerator / denominator, 6)


def _tenant_predicate_sql(alias: str) -> str:
    return f"((:tenant_id IS NULL AND {alias}.tenant_id IS NULL) OR {alias}.tenant_id = :tenant_id)"


def base_params(project: Project) -> dict[str, Any]:
    return {"project_id": project.id, "tenant_id": project.tenant_id}
