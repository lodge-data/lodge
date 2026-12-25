"""History checks for tabular ontology materialization."""

from __future__ import annotations

import uuid

from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.models.tables.tabular_ontology import EntityTabularContribution
from backend.modules.ontology.tabular_mapping.common import _tenant_filter


def datatable_has_prior_tabular_outputs(
    session: Session,
    *,
    datatable_id: uuid.UUID,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> bool:
    stmt = (
        select(EntityTabularContribution.id)
        .where(
            col(EntityTabularContribution.datatable_id) == datatable_id,
            col(EntityTabularContribution.project_id) == project_id,
        )
        .limit(1)
    )
    stmt = _tenant_filter(stmt, EntityTabularContribution, tenant_id)
    if session.execute(stmt).first() is not None:
        return True

    return (
        session.execute(
            text(
                """
                SELECT 1
                FROM entities
                WHERE project_id = :project_id
                  AND ((:tenant_id IS NULL AND tenant_id IS NULL)
                       OR tenant_id = :tenant_id)
                  AND properties->'_tabular'->>'datatable_id' = :datatable_id
                LIMIT 1
                """
            ),
            {
                "tenant_id": tenant_id,
                "project_id": project_id,
                "datatable_id": str(datatable_id),
            },
        ).first()
        is not None
    )
