"""Set-based completeness checks for tabular identifier claims."""

from __future__ import annotations

import uuid

from sqlalchemy import text
from sqlmodel import Session

from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.tabular_mapping.identifiers.types import (
    TabularIdentifierClaimSpec,
)


def mapping_has_missing_source_defined_claims(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    mapping: TabularOntologyMapping,
    entity_type_name: str,
    specs: list[TabularIdentifierClaimSpec],
) -> bool:
    params = {
        "tenant_id": tenant_id,
        "mapping_id": mapping.id,
        "project_id": mapping.project_id,
        "entity_type_name": entity_type_name,
    }
    for spec in specs:
        row = session.execute(
            text(
                """
                SELECT 1
                FROM entity_tabular_contributions contribution
                WHERE contribution.mapping_id = :mapping_id
                  AND contribution.project_id = :project_id
                  AND contribution.entity_id IS NOT NULL
                  AND ((:tenant_id IS NULL AND contribution.tenant_id IS NULL)
                       OR contribution.tenant_id = :tenant_id)
                  AND NULLIF(
                        COALESCE(
                            contribution.source_columns ->> :source_column,
                            contribution.identity_values ->> :source_column
                        ),
                        ''
                      ) IS NOT NULL
                  AND NOT EXISTS (
                      SELECT 1
                      FROM entity_identifier_claims claim
                      WHERE claim.project_id = contribution.project_id
                        AND claim.entity_tabular_contribution_id = contribution.id
                        AND claim.entity_id = contribution.entity_id
                        AND claim.entity_type_name = :entity_type_name
                        AND claim.namespace_name = :namespace_name
                        AND claim.revoked_at IS NULL
                        AND ((:tenant_id IS NULL AND claim.tenant_id IS NULL)
                             OR claim.tenant_id = :tenant_id)
                        AND claim.metadata_json ->> 'source_column' = :source_column
                  )
                LIMIT 1
                """
            ),
            {
                **params,
                "namespace_name": spec.namespace_name,
                "source_column": spec.column,
            },
        ).first()
        if row is not None:
            return True
    return False
