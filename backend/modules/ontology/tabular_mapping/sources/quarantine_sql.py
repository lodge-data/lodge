"""SQL snippets shared by tabular source quarantine and audit checks."""

from __future__ import annotations


def unsupported_inactive_entity_sql() -> str:
    return unsupported_entity_sql(mapping_filter="m.status != 'active'")


def unsupported_inactive_relationship_sql() -> str:
    return unsupported_relationship_sql(mapping_filter="m.status != 'active'")


def inactive_mapping_candidate_counts_sql() -> str:
    return f"""
        WITH inactive_mapping_ids AS (
            SELECT array_agg(mapping.id) AS ids
            FROM tabular_ontology_mappings mapping
            WHERE mapping.project_id = :project_id
              AND {tenant_sql("mapping")}
              AND mapping.status != 'active'
        ),
        candidates AS MATERIALIZED (
            SELECT c.entity_id, c.relationship_id
            FROM entity_tabular_contributions c, inactive_mapping_ids ids
            WHERE {tenant_sql("c")}
              AND c.mapping_id = ANY(ids.ids)
              AND (c.entity_id IS NOT NULL OR c.relationship_id IS NOT NULL)
            UNION
            SELECT NULL::uuid, assertion.relationship_id
            FROM tabular_relationship_assertions assertion
            JOIN entity_tabular_contributions c
              ON c.id = assertion.entity_tabular_contribution_id,
                 inactive_mapping_ids ids
            WHERE {tenant_sql("c")}
              AND c.mapping_id = ANY(ids.ids)
        )
        SELECT
            (
                SELECT count(*)::bigint
                FROM candidates candidate
                JOIN entities e
                  ON e.id = candidate.entity_id
                 AND e.project_id = :project_id
                 AND {tenant_sql("e")}
                 AND e.archived_at IS NULL
            ) AS active_entity_candidates,
            (
                SELECT count(*)::bigint
                FROM candidates candidate
                JOIN entity_relationships r
                  ON r.id = candidate.relationship_id
                 AND r.project_id = :project_id
                 AND {tenant_sql("r")}
            ) AS relationship_candidates
        """


def unsupported_entity_sql(*, mapping_filter: str) -> str:
    """Bind ``:active_revision_id`` to the selected scope's active graph revision."""

    return f"""
        SELECT DISTINCT e.id AS entity_id, c.mapping_id
        FROM entity_tabular_contributions c
        JOIN tabular_ontology_mappings m ON m.id = c.mapping_id
        JOIN entities e ON e.id = c.entity_id
        WHERE c.project_id = :project_id
          AND {tenant_sql("c")}
          AND c.entity_id IS NOT NULL
          AND {mapping_filter}
          AND e.project_id = :project_id
          AND {tenant_sql("e")}
          AND e.archived_at IS NULL
          AND NOT EXISTS (
            SELECT 1
            FROM entity_tabular_contributions other
            JOIN tabular_ontology_mappings other_mapping ON other_mapping.id = other.mapping_id
            WHERE other.entity_id = e.id
              AND other.project_id = :project_id
              AND {tenant_sql("other")}
              AND other.mapping_id != c.mapping_id
              AND other_mapping.status = 'active'
          )
          AND NOT EXISTS (
            SELECT 1
            FROM entity_document_contributions doc
            WHERE doc.entity_id = e.id
              AND {tenant_sql("doc")}
          )
          AND NOT EXISTS (
            SELECT 1
            FROM ontology_entity_contributions contribution
            WHERE contribution.canonical_entity_id = e.id
              AND contribution.project_id = :project_id
              AND {tenant_sql("contribution")}
              AND contribution.status NOT IN ('stale', 'rejected', 'deleted')
          )
          -- A merged record is supported by the records folded into it too.
          AND NOT EXISTS (
            SELECT 1
            FROM entity_graph_effective_memberships membership
            JOIN entity_tabular_contributions folded
              ON folded.entity_id = membership.member_entity_id
             AND folded.project_id = :project_id
            JOIN tabular_ontology_mappings folded_mapping
              ON folded_mapping.id = folded.mapping_id AND folded_mapping.status = 'active'
            WHERE membership.revision_id = CAST(:active_revision_id AS uuid)
              AND membership.canonical_entity_id = e.id
              AND membership.member_entity_id <> e.id
          )
        """


def unsupported_relationship_sql(*, mapping_filter: str) -> str:
    return f"""
        WITH candidates AS MATERIALIZED (
            SELECT c.relationship_id, c.mapping_id
            FROM entity_tabular_contributions c
            JOIN tabular_ontology_mappings m ON m.id = c.mapping_id
            WHERE c.project_id = :project_id
              AND {tenant_sql("c")}
              AND c.relationship_id IS NOT NULL
              AND {mapping_filter}
            UNION
            SELECT assertion.relationship_id, c.mapping_id
            FROM tabular_relationship_assertions assertion
            JOIN entity_tabular_contributions c
              ON c.id = assertion.entity_tabular_contribution_id
            JOIN tabular_ontology_mappings m ON m.id = c.mapping_id
            WHERE c.project_id = :project_id
              AND {tenant_sql("c")}
              AND {mapping_filter}
        )
        SELECT DISTINCT r.id AS relationship_id, c.mapping_id
        FROM candidates c
        JOIN entity_relationships r ON r.id = c.relationship_id
        WHERE r.project_id = :project_id
          AND {tenant_sql("r")}
          AND NOT EXISTS (
            SELECT 1
            FROM ontology_relationship_contributions contribution
            WHERE contribution.relationship_id = r.id
              AND contribution.project_id = :project_id
              AND {tenant_sql("contribution")}
              AND contribution.status = 'active'
          )
          AND NOT EXISTS (
            SELECT 1
            FROM entity_tabular_contributions other
            JOIN tabular_ontology_mappings other_mapping ON other_mapping.id = other.mapping_id
            WHERE other.relationship_id = r.id
              AND other.project_id = :project_id
              AND {tenant_sql("other")}
              AND other.mapping_id != c.mapping_id
              AND other_mapping.status = 'active'
          )
          AND NOT EXISTS (
            SELECT 1
            FROM tabular_relationship_assertions other_assertion
            JOIN entity_tabular_contributions other
              ON other.id = other_assertion.entity_tabular_contribution_id
            JOIN tabular_ontology_mappings other_mapping ON other_mapping.id = other.mapping_id
            WHERE other_assertion.relationship_id = r.id
              AND other.project_id = :project_id
              AND {tenant_sql("other")}
              AND other.mapping_id != c.mapping_id
              AND other_mapping.status = 'active'
          )
        """


def tenant_sql(alias: str) -> str:
    return f"((:tenant_id IS NULL AND {alias}.tenant_id IS NULL) OR {alias}.tenant_id = :tenant_id)"


__all__ = [
    "inactive_mapping_candidate_counts_sql",
    "tenant_sql",
    "unsupported_entity_sql",
    "unsupported_inactive_entity_sql",
    "unsupported_inactive_relationship_sql",
    "unsupported_relationship_sql",
]
