"""Small mapping CTEs shared by cold and warm claim certification."""

from backend.core.ontology.branch_visibility import same_scope_sql


def mapping_certification_ctes(mapping_scope: str) -> str:
    return f"""
mapping_properties AS MATERIALIZED (
  SELECT
    mapping.id,
    mapping.datatable_id,
    mapping.project_branch_id,
    mapping.version,
    mapping.schema_fingerprint,
    count(*) FILTER (WHERE trim(BOTH '_' FROM regexp_replace(
      translate(btrim(property_mapping->>'property'),
                'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'),
      '[^a-z0-9_]+', '_', 'g'
    )) = :namespace_name) AS configured_matches,
    max(property_mapping->>'property') FILTER (
      WHERE trim(BOTH '_' FROM regexp_replace(
        translate(btrim(property_mapping->>'property'),
                  'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'),
        '[^a-z0-9_]+', '_', 'g'
      )) = :namespace_name
    ) AS claim_property,
    max(property_mapping->>'column') FILTER (
      WHERE trim(BOTH '_' FROM regexp_replace(
        translate(btrim(property_mapping->>'property'),
                  'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'),
        '[^a-z0-9_]+', '_', 'g'
      )) = :namespace_name
    ) AS claim_column,
    bool_and(COALESCE(property_mapping->>'type', 'string')
             NOT IN ('json', 'jsonb', 'object', 'array')) AS scalar_only
  FROM tabular_ontology_mappings mapping
  LEFT JOIN LATERAL jsonb_array_elements(
    COALESCE(mapping.mapping_config->'property_mappings', '[]'::jsonb)
  ) property_mapping ON TRUE
  WHERE mapping.project_id = :project_id
    AND ((:tenant_id IS NULL AND mapping.tenant_id IS NULL)
         OR mapping.tenant_id = :tenant_id)
    AND {mapping_scope}
    AND mapping.mapping_config->>'entity_type' = :entity_type_name
  GROUP BY mapping.id, mapping.datatable_id, mapping.project_branch_id,
           mapping.version, mapping.schema_fingerprint
), certified_mappings AS MATERIALIZED (
  SELECT
    properties.id,
    properties.schema_fingerprint,
    properties.claim_property,
    CASE
      WHEN identity.identity_matches = 1
       AND (properties.configured_matches = 0 OR (
         properties.claim_column = identity.identity_column
         AND properties.claim_property = :namespace_name
       ))
      THEN identity.identity_column
      ELSE NULL
    END AS nested_identity_column
  FROM mapping_properties properties
  LEFT JOIN LATERAL (
    SELECT count(*) AS identity_matches, max(identity_column) AS identity_column
    FROM jsonb_array_elements_text(COALESCE((
      SELECT mapping_config->'identity_columns'
      FROM tabular_ontology_mappings
      WHERE id = properties.id
    ), '[]'::jsonb)) identity_column
    WHERE trim(BOTH '_' FROM regexp_replace(
      translate(btrim(identity_column),
                'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'),
      '[^a-z0-9_]+', '_', 'g'
    )) = :namespace_name
  ) identity ON TRUE
  WHERE properties.configured_matches <= 1
    AND identity.identity_matches <= 1
    AND properties.scalar_only
    AND (identity.identity_matches = 0
         OR properties.configured_matches = 0
         OR (properties.claim_column = identity.identity_column
             AND properties.claim_property = :namespace_name))
    AND (properties.configured_matches = 1
         OR identity.identity_matches = 1
         OR NOT EXISTS (
           SELECT 1
           FROM tabular_ontology_mappings predecessor
           WHERE predecessor.project_id = :project_id
             AND predecessor.datatable_id = properties.datatable_id
             AND {
        same_scope_sql(
            "predecessor.project_branch_id",
            "properties.project_branch_id",
            left_table="tabular_ontology_mappings",
            right_table="tabular_ontology_mappings",
        )
    }
             AND predecessor.version < properties.version
             AND predecessor.mapping_config->>'entity_type' = :entity_type_name
         ))
)
"""


__all__ = ["mapping_certification_ctes"]
