"""Support and sample collectors for ontology relationship audits."""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session

from backend.core.ontology.branch_visibility import same_scope_sql
from backend.models.projects.projects import Project
from backend.modules.ontology.e2e_path_audit.shared import (
    jsonb_locator_present_sql,
    one,
    row_dict,
    rows,
    tenant_predicate_sql,
)
from backend.modules.ontology.identity_resolution.revisions.revision_sql import (
    effective_revision_membership_cte,
)


def relationship_contribution_integrity(
    session: Session,
    project: Project,
) -> dict[str, Any]:
    return row_dict(
        one(
            session,
            _contribution_integrity_sql(project),
            project,
        )
    )


def _exact_tenant_predicate(alias: str, project: Project) -> str:
    if project.tenant_id is None:
        return f"{alias}.tenant_id IS NULL"
    return f"{alias}.tenant_id = :tenant_id"


def _contribution_integrity_sql(project: Project) -> str:
    contribution_tenant_predicate = _exact_tenant_predicate("c", project)
    relationship_tenant_predicate = _exact_tenant_predicate("r", project)
    relationship_same_branch = same_scope_sql(
        "relationship.project_branch_id",
        "source_row.project_branch_id",
        left_table="entity_relationships",
        right_table="entity_tabular_contributions",
    )
    # Owners, not labels: a merged branch's rows are Main's under either label.
    assertion_same_branch = same_scope_sql(
        "compact.project_branch_id",
        "source_row.project_branch_id",
        left_table="tabular_relationship_assertions",
        right_table="entity_tabular_contributions",
    )
    return f"""
        SELECT
            unbound.unbound_contributions,
            bound.missing_relationship_contributions,
            bound.relationship_read_model_mismatch_contributions,
            compact.branch_scope_mismatch_assertions,
            compact.source_kind_mismatch_assertions,
            compact.relationship_scope_mismatch_assertions,
            compact.reserved_branch_scope_assertions
        FROM (
            SELECT count(*)::bigint AS unbound_contributions
            FROM ontology_relationship_evidence c
            WHERE c.project_id = :project_id
              AND {contribution_tenant_predicate}
              AND c.status = 'active'
              AND c.relationship_id IS NULL
        ) unbound
        CROSS JOIN (
            SELECT
                count(*) FILTER (
                    WHERE NOT EXISTS (
                        SELECT 1
                        FROM entity_relationships r
                        WHERE r.id = c.relationship_id
                          AND r.project_id = :project_id
                          AND {relationship_tenant_predicate}
                    )
                )::bigint AS missing_relationship_contributions,
                count(*) FILTER (
                    WHERE EXISTS (
                        SELECT 1
                        FROM entity_relationships r
                        WHERE r.id = c.relationship_id
                          AND r.project_id = :project_id
                          AND {relationship_tenant_predicate}
                          AND (
                            c.from_entity_id IS DISTINCT FROM r.from_entity_id
                            OR c.to_entity_id IS DISTINCT FROM r.to_entity_id
                            OR c.relationship_type IS DISTINCT FROM r.relationship_type
                          )
                    )
                )::bigint AS relationship_read_model_mismatch_contributions
            FROM ontology_relationship_evidence c
            WHERE c.project_id = :project_id
              AND {contribution_tenant_predicate}
              AND c.status = 'active'
              AND c.relationship_id IS NOT NULL
        ) bound
        CROSS JOIN (
            SELECT
                count(*) FILTER (
                    WHERE NOT ({assertion_same_branch})
                )::bigint AS branch_scope_mismatch_assertions,
                count(*) FILTER (
                    WHERE source_row.entity_id IS NULL
                       OR source_row.relationship_id IS NOT NULL
                )::bigint AS source_kind_mismatch_assertions,
                count(*) FILTER (
                    WHERE relationship.project_id IS DISTINCT FROM source_row.project_id
                       OR relationship.tenant_id IS DISTINCT FROM source_row.tenant_id
                       OR NOT ({relationship_same_branch})
                )::bigint AS relationship_scope_mismatch_assertions,
                count(*) FILTER (
                    WHERE source_row.project_branch_id =
                        '00000000-0000-0000-0000-000000000000'::uuid
                )::bigint AS reserved_branch_scope_assertions
            FROM tabular_relationship_assertions compact
            JOIN entity_tabular_contributions source_row
              ON source_row.id = compact.entity_tabular_contribution_id
            JOIN entity_relationships relationship
              ON relationship.id = compact.relationship_id
            WHERE source_row.project_id = :project_id
              AND {contribution_tenant_predicate.replace("c.", "source_row.")}
        ) compact
    """


def relationship_support_distribution(
    session: Session,
    project: Project,
    *,
    total_edges: int,
    relationships_are_known_valid: bool = False,
) -> dict[str, Any]:
    contribution_tenant_predicate = _exact_tenant_predicate("c", project)
    relationship_tenant_predicate = _exact_tenant_predicate("r", project)
    relationship_scope_cte = ""
    relationship_join = ""
    if not relationships_are_known_valid:
        relationship_scope_cte = f"""
            valid_relationships AS MATERIALIZED (
                SELECT r.id
                FROM entity_relationships r
                WHERE r.project_id = :project_id
                  AND {relationship_tenant_predicate}
            ),
        """
        relationship_join = """
                JOIN valid_relationships r
                  ON r.id = c.relationship_id
        """
    return row_dict(
        one(
            session,
            f"""
            WITH {relationship_scope_cte}
            support AS (
                SELECT
                    c.relationship_id,
                    count(*)::bigint AS contribution_count,
                    bool_or(
                        c.source_asset_kind IS NOT NULL
                        AND c.source_asset_id IS NOT NULL
                    ) AS has_source_asset,
                    bool_or({jsonb_locator_present_sql("c.evidence_locator")})
                        AS has_evidence_locator,
                    bool_or({jsonb_locator_present_sql("c.source_locator")})
                        AS has_source_locator,
                    bool_or(
                        {jsonb_locator_present_sql("c.evidence_locator")}
                        OR {jsonb_locator_present_sql("c.source_locator")}
                    ) AS has_any_locator
                FROM ontology_relationship_evidence c
                {relationship_join}
                WHERE c.project_id = :project_id
                  AND {contribution_tenant_predicate}
                  AND c.status = 'active'
                  AND c.relationship_id IS NOT NULL
                GROUP BY c.relationship_id
            ),
            support_stats AS (
                SELECT
                    count(*)::bigint AS supported_edges,
                    count(*) FILTER (WHERE has_source_asset)::bigint
                        AS supported_edges_with_source_asset,
                    count(*) FILTER (WHERE NOT has_source_asset)::bigint
                        AS supported_edges_missing_source_asset,
                    count(*) FILTER (WHERE has_evidence_locator)::bigint
                        AS supported_edges_with_evidence_locator,
                    count(*) FILTER (WHERE NOT has_evidence_locator)::bigint
                        AS supported_edges_missing_evidence_locator,
                    count(*) FILTER (WHERE has_source_locator)::bigint
                        AS supported_edges_with_source_locator,
                    count(*) FILTER (WHERE has_any_locator)::bigint
                        AS supported_edges_with_lineage_locator,
                    count(*) FILTER (WHERE has_any_locator)::bigint
                        AS supported_edges_with_any_locator,
                    min(contribution_count)::bigint AS min_support,
                    max(contribution_count)::bigint AS max_support,
                    avg(contribution_count)::float AS avg_support,
                    percentile_cont(0.5)
                        WITHIN GROUP (ORDER BY contribution_count)::float AS p50_support,
                    percentile_cont(0.95)
                        WITHIN GROUP (ORDER BY contribution_count)::float AS p95_support
                FROM support
            )
            SELECT
                CAST(:total_edges AS bigint) AS total_edges,
                coalesce(s.supported_edges, 0)::bigint AS supported_edges,
                coalesce(s.supported_edges_with_source_asset, 0)::bigint
                    AS supported_edges_with_source_asset,
                coalesce(s.supported_edges_missing_source_asset, 0)::bigint
                    AS supported_edges_missing_source_asset,
                coalesce(s.supported_edges_with_evidence_locator, 0)::bigint
                    AS supported_edges_with_evidence_locator,
                coalesce(s.supported_edges_missing_evidence_locator, 0)::bigint
                    AS supported_edges_missing_evidence_locator,
                coalesce(s.supported_edges_with_source_locator, 0)::bigint
                    AS supported_edges_with_source_locator,
                coalesce(s.supported_edges_with_lineage_locator, 0)::bigint
                    AS supported_edges_with_lineage_locator,
                coalesce(s.supported_edges_with_any_locator, 0)::bigint
                    AS supported_edges_with_any_locator,
                greatest(
                    CAST(:total_edges AS bigint) - coalesce(s.supported_edges, 0),
                    0
                )::bigint AS unsupported_edges,
                s.min_support,
                s.max_support,
                s.avg_support,
                s.p50_support,
                s.p95_support
            FROM support_stats s
            """,
            project,
            {"total_edges": total_edges},
        )
    )


def relationship_high_support_samples(
    session: Session,
    project: Project,
    *,
    sample_size: int,
    support_distribution: dict[str, Any],
    use_staged_memberships: bool,
    active_revision_id: uuid.UUID | None,
) -> list[dict[str, Any]]:
    if sample_size <= 0:
        return []
    max_support = int(support_distribution.get("max_support") or 0)
    sample_rows = rows(
        session,
        _sample_sql(
            high_support=max_support > 1,
            use_staged_memberships=use_staged_memberships,
            active_revision_id=active_revision_id,
        ),
        project,
        {"sample_size": sample_size, "active_revision_id": active_revision_id},
    )
    return [row_dict(row) for row in sample_rows]


def _sample_sql(
    *,
    high_support: bool,
    use_staged_memberships: bool,
    active_revision_id: uuid.UUID | None,
) -> str:
    with_parts: list[str] = []
    if active_revision_id is not None and not use_staged_memberships:
        with_parts.append(effective_revision_membership_cte(include_self_overrides=True))
    with_parts.append(
        f"""
        support AS (
            SELECT relationship_id, count(*)::bigint AS contribution_count
            FROM ontology_relationship_evidence c
            JOIN entity_relationships r
              ON r.id = c.relationship_id
             AND r.project_id = :project_id
             AND {tenant_predicate_sql("r")}
            WHERE c.project_id = :project_id
              AND {tenant_predicate_sql("c")}
              AND c.status = 'active'
              AND c.relationship_id IS NOT NULL
            GROUP BY relationship_id
        )
        """
    )
    support_order = (
        "contribution_count DESC, relationship_id ASC" if high_support else "relationship_id ASC"
    )
    with_parts.append(
        f"""
        selected_support AS (
            SELECT relationship_id, contribution_count
            FROM support
            ORDER BY {support_order}
            LIMIT :sample_size
        )
        """
    )
    sample_table = "selected_support"
    membership_table = (
        "tmp_relationship_audit_endpoint_memberships"
        if use_staged_memberships
        else "effective_revision_memberships"
    )
    from_member_join = ""
    to_member_join = ""
    from_id = "r.from_entity_id"
    to_id = "r.to_entity_id"
    if active_revision_id is not None:
        from_member_join = f"""
            LEFT JOIN {membership_table} from_m
              ON from_m.member_entity_id = r.from_entity_id
        """
        to_member_join = f"""
            LEFT JOIN {membership_table} to_m
              ON to_m.member_entity_id = r.to_entity_id
        """
        from_id = "COALESCE(from_m.canonical_entity_id, r.from_entity_id)"
        to_id = "COALESCE(to_m.canonical_entity_id, r.to_entity_id)"
    order_by = (
        "support.contribution_count DESC, support.relationship_id ASC"
        if high_support
        else "support.relationship_id ASC"
    )
    with_prefix = (
        "WITH RECURSIVE"
        if active_revision_id is not None and not use_staged_memberships
        else "WITH"
    )
    with_clause = f"{with_prefix} {','.join(with_parts)}" if with_parts else ""
    return f"""
        {with_clause}
        SELECT
            r.id AS relationship_id,
            r.relationship_type,
            f.entity_type AS from_entity_type,
            f.canonical_name AS from_entity_name,
            t.entity_type AS to_entity_type,
            t.canonical_name AS to_entity_name,
            support.contribution_count,
            r.projector_id
        FROM {sample_table} support
        JOIN entity_relationships r
          ON r.id = support.relationship_id
         AND r.project_id = :project_id
         AND {tenant_predicate_sql("r")}
{from_member_join}
{to_member_join}
        JOIN entities f
          ON f.id = {from_id}
         AND f.project_id = :project_id
         AND {tenant_predicate_sql("f")}
         AND f.archived_at IS NULL
        JOIN entities t
          ON t.id = {to_id}
         AND t.project_id = :project_id
         AND {tenant_predicate_sql("t")}
         AND t.archived_at IS NULL
        WHERE {from_id} != {to_id}
        ORDER BY {order_by}
        LIMIT :sample_size
        """


__all__ = [
    "relationship_contribution_integrity",
    "relationship_high_support_samples",
    "relationship_support_distribution",
]
