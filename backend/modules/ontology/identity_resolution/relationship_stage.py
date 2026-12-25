"""Staging helpers for relationship identity coverage audits."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import text
from sqlmodel import Session


@dataclass(frozen=True)
class RelationshipIdentifierSpec:
    mapping_id: uuid.UUID
    datatable_id: uuid.UUID
    datatable_name: str | None
    source_entity_type: str
    relationship_type: str | None
    target_entity_type: str
    target_namespace_name: str
    target_id_column: str
    target_name_column: str | None


def prepare_relationship_rows_stage(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    specs: list[RelationshipIdentifierSpec],
) -> None:
    session.execute(text("DROP TABLE IF EXISTS pg_temp.identity_relationship_rows_stage"))
    session.execute(text("DROP TABLE IF EXISTS pg_temp.identity_relationship_specs_stage"))
    if not specs:
        return
    session.execute(
        text(
            """
            CREATE TEMP TABLE identity_relationship_specs_stage (
                mapping_id uuid NOT NULL,
                relationship_type text NOT NULL,
                target_id_column text NOT NULL
            ) ON COMMIT DROP
            """
        )
    )
    spec_rows = [
        {
            "mapping_id": spec.mapping_id,
            "relationship_type": spec.relationship_type,
            "target_id_column": spec.target_id_column,
        }
        for spec in specs
        if spec.relationship_type is not None
    ]
    if not spec_rows:
        session.execute(
            text(
                """
                CREATE TEMP TABLE identity_relationship_rows_stage (
                    mapping_id uuid NOT NULL,
                    relationship_type text NOT NULL,
                    row_key text NOT NULL,
                    projected_target_rows bigint NOT NULL,
                    projected_target_id_rows bigint NOT NULL
                ) ON COMMIT DROP
                """
            )
        )
        return
    session.execute(
        text(
            """
            INSERT INTO identity_relationship_specs_stage (
                mapping_id,
                relationship_type,
                target_id_column
            ) VALUES (
                :mapping_id,
                :relationship_type,
                :target_id_column
            )
            """
        ),
        spec_rows,
    )
    session.execute(
        text(
            """
            CREATE TEMP TABLE identity_relationship_rows_stage
            ON COMMIT DROP
            AS
            SELECT
                contribution.mapping_id,
                relationship.relationship_type,
                contribution.row_key,
                count(*)::bigint AS projected_target_rows,
                count(*) FILTER (
                    WHERE NULLIF(
                        COALESCE(
                            contribution.identity_values ->> specs.target_id_column,
                            contribution.source_columns ->> specs.target_id_column
                        ),
                        ''
                    ) IS NOT NULL
                )::bigint AS projected_target_id_rows
            FROM entity_tabular_contributions contribution
            JOIN identity_relationship_specs_stage specs
              ON specs.mapping_id = contribution.mapping_id
            JOIN entity_relationships relationship
              ON relationship.id = contribution.relationship_id
             AND relationship.relationship_type = specs.relationship_type
            WHERE contribution.project_id = :project_id
              AND contribution.relationship_id IS NOT NULL
              AND ((:tenant_id IS NULL AND contribution.tenant_id IS NULL)
                   OR contribution.tenant_id = :tenant_id)
            GROUP BY
                contribution.mapping_id,
                relationship.relationship_type,
                contribution.row_key
            """
        ),
        {"project_id": project_id, "tenant_id": tenant_id},
    )
    session.execute(
        text(
            """
            CREATE INDEX identity_relationship_rows_stage_lookup_idx
            ON identity_relationship_rows_stage (
                mapping_id,
                relationship_type,
                row_key
            )
            """
        )
    )
    session.execute(text("ANALYZE identity_relationship_rows_stage"))
