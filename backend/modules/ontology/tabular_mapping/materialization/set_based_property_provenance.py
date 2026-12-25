"""Set-based expansion of durable tabular contribution evidence."""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_visibility import same_scope_sql
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.projection.contract import ProjectionEnvelope
from backend.modules.ontology.tabular_mapping.common import MappingValidation
from backend.modules.ontology.tabular_mapping.materialization.canonical_name_provenance import (
    CANONICAL_NAME_SOURCE_COLUMNS_SQL,
    NAME_WHITESPACE,
    template_has_literal,
)

# Naive ISO timestamps (space-separated) that the value hash rewrites to 'T' form.
_NAIVE_TIMESTAMP_PATTERN_SQL = "'^[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}'"


@dataclass(frozen=True)
class PropertyProvenanceWriteSummary:
    inserted: int
    updated: int
    reused: int
    deleted: int
    desired: int


def _column_type(datatable: DataTable, name: str) -> str:
    for column in datatable.columns or []:
        if str(column.get("name")) == name:
            return str(column.get("type") or "").upper()
    return ""


def _specs(datatable: DataTable, validation: MappingValidation) -> list[dict[str, Any]]:
    specs: list[dict[str, Any]] = [
        {
            "property_name": "canonical_name",
            "source": "canonical_name",
            "value_type_hint": "string",
        }
    ]
    specs.extend(
        {
            "property_name": f"_identity.{column}",
            "source": "identity",
            "column": column,
            "source_columns": [column],
            "value_type_hint": _column_type(datatable, column),
        }
        for column in validation.identity_columns
    )
    specs.extend(
        {
            "property_name": item["property"],
            "source": "column",
            "column": item["column"],
            "source_columns": [item["column"]],
            "value_type_hint": item.get("type") or _column_type(datatable, item["column"]),
            "parse_json": item.get("type") == "json",
        }
        for item in validation.property_mappings
    )
    return specs


def write_tabular_property_provenance_set_based(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    run: TabularOntologyMaterializationRun,
    validation: MappingValidation,
    tenant_id: uuid.UUID | None,
    entity_projection_envelope: ProjectionEnvelope,
    property_provenance_emitter: dict[str, Any],
    contribution_ids: list[uuid.UUID],
) -> PropertyProvenanceWriteSummary:
    """Expand one bounded contribution page from durable source JSON in SQL."""

    if session.get_bind().dialect.name != "postgresql":
        raise RuntimeError("set-based tabular property provenance requires PostgreSQL")
    if not contribution_ids:
        return PropertyProvenanceWriteSummary(0, 0, 0, 0, 0)
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:lock_key, 0))"),
        {"lock_key": f"tabular-property:{mapping.id}"},
    )
    audit = {
        "projection_run_id": entity_projection_envelope.run_id,
        "projector_id": entity_projection_envelope.projector_id,
        "write_scope": entity_projection_envelope.write_scope,
        "review_status": entity_projection_envelope.review_status,
    }
    result = session.execute(
        text(
            f"""
            WITH requested_sources AS MATERIALIZED (
                SELECT c.id AS contribution_id, c.source_columns::json AS source_json
                FROM entity_tabular_contributions AS c
                WHERE c.id = ANY(CAST(:contribution_ids AS uuid[]))
                  AND c.mapping_id = :mapping_id
                  AND c.project_id = :project_id
                  AND c.tenant_id IS NOT DISTINCT FROM :tenant_id
                  AND {
                same_scope_sql(
                    "c.project_branch_id",
                    ":project_branch_id",
                    left_table="entity_tabular_contributions",
                )
            }
            ), specs AS (
                SELECT value AS spec
                FROM jsonb_array_elements(CAST(:specs AS jsonb))
            ), raw_values AS (
                SELECT c.id AS contribution_id, c.tenant_id, c.project_branch_id,
                       c.entity_id, c.row_key, c.identity_values,
                       c.source_transaction_id,
                       CASE WHEN s.spec->>'source' = 'canonical_name'
                         THEN jsonb_set(s.spec, '{{source_columns}}',
                           __canonical_name_source_columns__)
                         ELSE s.spec END AS spec,
                       CASE s.spec->>'source'
                         WHEN 'canonical_name' THEN to_json(e.canonical_name)::text
                         ELSE (r.source_json -> (s.spec->>'column'))::text
                       END AS value_text
                FROM entity_tabular_contributions AS c
                JOIN entities AS e ON e.id = c.entity_id
                JOIN requested_sources AS r ON r.contribution_id = c.id
                CROSS JOIN specs AS s
                WHERE c.id = ANY(CAST(:contribution_ids AS uuid[]))
                  AND c.entity_id IS NOT NULL
                  AND c.tenant_id IS NOT DISTINCT FROM :tenant_id
                  AND c.mapping_id = :mapping_id
                  AND c.project_id = :project_id
                  AND {
                same_scope_sql(
                    "c.project_branch_id",
                    ":project_branch_id",
                    left_table="entity_tabular_contributions",
                )
            }
            ), parsed AS (
                SELECT *, value_text::json AS outer_json
                FROM raw_values
            ), decoded AS (
                SELECT *, CASE WHEN spec->>'parse_json' = 'true'
                  THEN (outer_json #>> '{{}}')::json
                  ELSE outer_json END AS value_json
                FROM parsed
            ), usable AS (
                SELECT *, value_json::jsonb AS value
                FROM decoded
                WHERE value_text IS NOT NULL
                  AND value_text <> '""'
                  AND value_json IS NOT NULL
                  AND json_typeof(value_json) <> 'null'
            ), values_to_write AS (
                SELECT u.*,
                  encode(digest(convert_to(
                    CASE WHEN lower(u.spec->>'value_type_hint') IN
                      ('float', 'float4', 'float8', 'double', 'double precision', 'real')
                      THEN lodge_python_float_text(u.value_text)
                      WHEN lower(u.spec->>'value_type_hint') IN
                        ('datetime', 'timestamp', 'time')
                        OR upper(u.spec->>'value_type_hint') LIKE 'TIMESTAMP%'
                        OR upper(u.spec->>'value_type_hint') LIKE 'DATETIME%'
                        OR upper(u.spec->>'value_type_hint') LIKE 'TIME%'
                        THEN lodge_canonical_json_text(
                          to_json(
                            CASE
                              WHEN json_typeof(u.value_json) = 'string'
                               AND u.value_json #>> '{{}}' ~
                                 {_NAIVE_TIMESTAMP_PATTERN_SQL}
                              THEN regexp_replace(u.value_json #>> '{{}}', ' ', 'T', 1, 1)
                              ELSE u.value_json #>> '{{}}'
                            END
                          )::json
                        )
                      ELSE lodge_canonical_json_text(u.value_json)
                    END, 'UTF8'), 'sha256'), 'hex')
                    AS value_fingerprint,
                  CASE
                    WHEN lower(u.spec->>'value_type_hint') = 'date' THEN 'date'
                    WHEN lower(u.spec->>'value_type_hint') IN ('datetime', 'timestamp', 'time')
                      OR upper(u.spec->>'value_type_hint') LIKE 'TIMESTAMP%'
                      OR upper(u.spec->>'value_type_hint') LIKE 'DATETIME%'
                      OR upper(u.spec->>'value_type_hint') LIKE 'TIME%' THEN 'datetime'
                    WHEN json_typeof(u.value_json) = 'object' THEN 'object'
                    WHEN json_typeof(u.value_json) = 'array' THEN 'array'
                    WHEN json_typeof(u.value_json) = 'boolean' THEN 'boolean'
                    WHEN json_typeof(u.value_json) = 'number' THEN 'number'
                    ELSE 'string'
                  END AS value_type
                FROM usable u
            ), classified AS (
                SELECT u.*,
                  CASE WHEN p.id IS NULL THEN 'inserted'
                    WHEN p.value_fingerprint IS NOT DISTINCT FROM u.value_fingerprint
                     AND p.value_type IS NOT DISTINCT FROM u.value_type
                     AND p.entity_id IS NOT DISTINCT FROM u.entity_id
                     AND p.source_id = :datatable_id
                     AND p.source_locator IS NOT DISTINCT FROM
                       jsonb_build_object('row_key', u.row_key)
                     AND p.output_locator IS NOT DISTINCT FROM
                       jsonb_build_object('property', u.spec->>'property_name')
                     AND p.source_columns IS NOT DISTINCT FROM u.spec->'source_columns'
                     AND p.identity_values IS NOT DISTINCT FROM u.identity_values
                     -- A source transaction and review/audit values describe
                     -- the evidence, so a changed value must refresh the row.
                     -- Materialization/projection run identifiers are attempt
                     -- lineage and stay stable on an otherwise identical retry.
                     AND p.source_transaction_id IS NOT DISTINCT FROM u.source_transaction_id
                     AND p.emitter IS NOT DISTINCT FROM CAST(:emitter AS jsonb)
                     AND p.confidence IS NOT DISTINCT FROM :confidence
                     AND p.review_status = :review_status
                     AND p.status = 'active' THEN 'reused'
                    ELSE 'updated' END AS action
                FROM values_to_write u
                LEFT JOIN ontology_property_provenance p
                  ON p.entity_tabular_contribution_id = u.contribution_id
                 AND p.property_name = u.spec->>'property_name'
                 AND p.target_kind = 'entity_property'
                 AND p.mapping_id = :mapping_id
                 AND p.project_id = :project_id
                 AND p.tenant_id IS NOT DISTINCT FROM :tenant_id
                 AND {
                same_scope_sql(
                    "p.project_branch_id",
                    ":project_branch_id",
                    left_table="ontology_property_provenance",
                )
            }
            ), stale AS (
                DELETE FROM ontology_property_provenance p
                WHERE p.entity_tabular_contribution_id = ANY(
                  CAST(:contribution_ids AS uuid[]))
                  AND p.target_kind = 'entity_property'
                  AND p.mapping_id = :mapping_id
                  AND p.project_id = :project_id
                  AND p.tenant_id IS NOT DISTINCT FROM :tenant_id
                  AND NOT EXISTS (
                    SELECT 1 FROM values_to_write u
                    WHERE u.contribution_id = p.entity_tabular_contribution_id
                      AND u.spec->>'property_name' = p.property_name)
                RETURNING p.id
            )
            , written AS (
            INSERT INTO ontology_property_provenance (
              id, created_at, updated_at, tenant_id, project_branch_id,
              project_id, target_kind, entity_id, relationship_id,
              property_name, value_fingerprint, value_type, source_kind,
              source_id, source_locator, output_locator, mapping_id,
              materialization_run_id, entity_tabular_contribution_id,
              source_transaction_id, source_columns, identity_values,
              emitter, confidence, status, projection_run_id, projector_id,
              write_scope, review_status
            )
            SELECT
              gen_random_uuid(), CURRENT_TIMESTAMP, CURRENT_TIMESTAMP,
              u.tenant_id, u.project_branch_id, :project_id,
              'entity_property', u.entity_id, NULL,
              u.spec->>'property_name', u.value_fingerprint, u.value_type,
              'datatable', :datatable_id,
              jsonb_build_object('row_key', u.row_key),
              jsonb_build_object('property', u.spec->>'property_name'),
              :mapping_id, :run_id, u.contribution_id,
              u.source_transaction_id, u.spec->'source_columns',
              u.identity_values, CAST(:emitter AS jsonb), :confidence,
              'active', :projection_run_id, :projector_id,
              :write_scope, :review_status
            FROM values_to_write AS u
            ON CONFLICT (entity_tabular_contribution_id, property_name, target_kind)
              WHERE entity_tabular_contribution_id IS NOT NULL
                AND target_kind = 'entity_property'
            DO UPDATE SET
              updated_at = CURRENT_TIMESTAMP,
              tenant_id = EXCLUDED.tenant_id,
              project_branch_id = EXCLUDED.project_branch_id,
              project_id = EXCLUDED.project_id,
              entity_id = EXCLUDED.entity_id,
              value_changed_at = CASE
                WHEN ROW(ontology_property_provenance.entity_id,
                         ontology_property_provenance.value_fingerprint)
                  IS DISTINCT FROM ROW(EXCLUDED.entity_id, EXCLUDED.value_fingerprint)
                THEN CURRENT_TIMESTAMP
                ELSE ontology_property_provenance.value_changed_at END,
              value_fingerprint = EXCLUDED.value_fingerprint,
              value_type = EXCLUDED.value_type,
              source_kind = EXCLUDED.source_kind,
              source_id = EXCLUDED.source_id,
              source_locator = EXCLUDED.source_locator,
              output_locator = EXCLUDED.output_locator,
              mapping_id = EXCLUDED.mapping_id,
              materialization_run_id = EXCLUDED.materialization_run_id,
              source_transaction_id = EXCLUDED.source_transaction_id,
              source_columns = EXCLUDED.source_columns,
              identity_values = EXCLUDED.identity_values,
              emitter = EXCLUDED.emitter,
              confidence = EXCLUDED.confidence,
              status = EXCLUDED.status,
              projection_run_id = EXCLUDED.projection_run_id,
              projector_id = EXCLUDED.projector_id,
              write_scope = EXCLUDED.write_scope,
              review_status = EXCLUDED.review_status
            WHERE ontology_property_provenance.project_id = :project_id
              AND ontology_property_provenance.mapping_id = :mapping_id
              AND ontology_property_provenance.tenant_id IS NOT DISTINCT FROM :tenant_id
              AND {
                same_scope_sql(
                    "ontology_property_provenance.project_branch_id",
                    ":project_branch_id",
                    left_table="ontology_property_provenance",
                )
            }
              AND ROW(
              ontology_property_provenance.tenant_id,
              ontology_property_provenance.project_branch_id,
              ontology_property_provenance.project_id,
              ontology_property_provenance.entity_id,
              ontology_property_provenance.value_fingerprint,
              ontology_property_provenance.value_type,
              ontology_property_provenance.source_kind,
              ontology_property_provenance.source_id,
              ontology_property_provenance.source_locator,
              ontology_property_provenance.output_locator,
              ontology_property_provenance.mapping_id,
              ontology_property_provenance.source_columns,
              ontology_property_provenance.identity_values,
              ontology_property_provenance.source_transaction_id,
              ontology_property_provenance.emitter,
              ontology_property_provenance.confidence,
              ontology_property_provenance.review_status,
              ontology_property_provenance.status,
              ontology_property_provenance.relationship_id
            ) IS DISTINCT FROM ROW(
              EXCLUDED.tenant_id, EXCLUDED.project_branch_id, EXCLUDED.project_id,
              EXCLUDED.entity_id, EXCLUDED.value_fingerprint, EXCLUDED.value_type,
              EXCLUDED.source_kind, EXCLUDED.source_id, EXCLUDED.source_locator,
              EXCLUDED.output_locator, EXCLUDED.mapping_id,
              EXCLUDED.source_columns, EXCLUDED.identity_values,
              EXCLUDED.source_transaction_id, EXCLUDED.emitter,
              EXCLUDED.confidence, EXCLUDED.review_status,
              EXCLUDED.status, EXCLUDED.relationship_id)
            RETURNING id
            )
            SELECT
              count(*) FILTER (WHERE action = 'inserted') AS inserted,
              count(*) FILTER (WHERE action = 'updated') AS updated,
              count(*) FILTER (WHERE action = 'reused') AS reused,
              (SELECT count(*) FROM stale) AS deleted,
              count(*) AS desired
            FROM classified
            """.replace("__canonical_name_source_columns__", CANONICAL_NAME_SOURCE_COLUMNS_SQL)
        ),
        {
            "specs": json.dumps(_specs(datatable, validation), separators=(",", ":")),
            "name_has_template": bool(validation.name_template),
            "name_template_literal": template_has_literal(validation),
            "name_template_tokens": json.dumps(list(validation.name_template_tokens)),
            "name_column": validation.name_column,
            "name_identity_columns": json.dumps(list(validation.identity_columns)),
            "name_whitespace": NAME_WHITESPACE,
            "contribution_ids": [str(value) for value in contribution_ids],
            "project_id": mapping.project_id,
            "tenant_id": tenant_id,
            "project_branch_id": entity_projection_envelope.project_branch_id,
            "datatable_id": datatable.id,
            "mapping_id": mapping.id,
            "run_id": run.id,
            "emitter": json.dumps(property_provenance_emitter or {}, ensure_ascii=False),
            "confidence": entity_projection_envelope.confidence,
            **audit,
        },
    )
    row = result.one()
    return PropertyProvenanceWriteSummary(
        inserted=int(row.inserted or 0),
        updated=int(row.updated or 0),
        reused=int(row.reused or 0),
        deleted=int(row.deleted or 0),
        desired=int(row.desired or 0),
    )


__all__ = ["PropertyProvenanceWriteSummary", "write_tabular_property_provenance_set_based"]
