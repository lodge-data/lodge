"""Relationship-source identifier coverage for identity-resolution audits."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.identity_resolution.relationship_stage import (
    RelationshipIdentifierSpec,
    prepare_relationship_rows_stage,
)
from backend.modules.ontology.identity_resolution.types import _normalize_key
from backend.modules.ontology.tabular_mapping.identifiers.claims import (
    compile_tabular_identifier_claim_specs,
)
from backend.modules.ontology.tabular_mapping.lineage import mappings_by_reference


def relationship_identifier_coverage(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project: Project,
    target_entity_type: str,
    sample_size: int,
) -> dict[str, Any]:
    """Report whether relationship facts include identifiers for a target type."""

    specs = _relationship_identifier_specs(
        session,
        tenant_id=tenant_id,
        project=project,
        target_entity_type=target_entity_type,
    )
    prepare_relationship_rows_stage(
        session,
        tenant_id=tenant_id,
        project_id=project.id,
        specs=specs,
    )
    sources = [
        _source_coverage(
            session,
            tenant_id=tenant_id,
            project_id=project.id,
            spec=spec,
            sample_size=sample_size,
        )
        for spec in specs
    ]
    missing_rows = sum(int(item["rows_missing_target_id_with_name"]) for item in sources)
    rows_with_names = sum(int(item["rows_with_target_name"]) for item in sources)
    rows_with_target_id = sum(int(item["rows_with_target_id"]) for item in sources)
    rows_resolved_by_relationship_contribution = sum(
        int(item["rows_resolved_by_relationship_contribution"]) for item in sources
    )
    rows_resolved_by_scoped_unresolved_target = sum(
        int(item["rows_resolved_by_scoped_unresolved_target"]) for item in sources
    )
    return {
        "source_count": len(sources),
        "rows_with_target_id": rows_with_target_id,
        "rows_resolved_by_relationship_contribution": (rows_resolved_by_relationship_contribution),
        "rows_resolved_by_scoped_unresolved_target": (rows_resolved_by_scoped_unresolved_target),
        "rows_with_target_name": rows_with_names,
        "rows_missing_target_id_with_name": missing_rows,
        "missing_identifier_ratio": _ratio(missing_rows, rows_with_names),
        "sources": sources,
    }


def _relationship_identifier_specs(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project: Project,
    target_entity_type: str,
) -> list[RelationshipIdentifierSpec]:
    mappings = _active_mappings(session, tenant_id=tenant_id, project=project)
    # References may store an earlier version id; key those to the current one too.
    mappings_by_id = mappings_by_reference(
        session, mappings, project_id=project.id, tenant_id=tenant_id
    )
    datatables = _datatables_by_id(
        session,
        tenant_id=tenant_id,
        project=project,
        datatable_ids={mapping.datatable_id for mapping in mappings},
    )
    specs: list[RelationshipIdentifierSpec] = []
    normalized_target = _normalize_key(target_entity_type)
    for mapping in mappings:
        config = dict(mapping.mapping_config or {})
        for relationship in config.get("relationship_mappings") or []:
            relationship_target = _normalize_key(str(relationship.get("target_entity_type") or ""))
            if relationship_target != normalized_target:
                continue
            source_columns = relationship.get("source_columns") or []
            if len(source_columns) != 1 or not isinstance(source_columns[0], str):
                continue
            namespace = _target_namespace_for_relationship(relationship, mappings_by_id)
            if namespace is None:
                continue
            datatable = datatables.get(mapping.datatable_id)
            specs.append(
                RelationshipIdentifierSpec(
                    mapping_id=mapping.id,
                    datatable_id=mapping.datatable_id,
                    datatable_name=datatable.display_name if datatable else None,
                    source_entity_type=_normalize_key(str(config.get("entity_type") or "")),
                    relationship_type=relationship.get("relationship_type"),
                    target_entity_type=normalized_target,
                    target_namespace_name=namespace,
                    target_id_column=source_columns[0],
                    target_name_column=_target_name_column(
                        config,
                        normalized_target,
                        source_columns[0],
                    ),
                )
            )
    return specs


def _source_coverage(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    spec: RelationshipIdentifierSpec,
    sample_size: int,
) -> dict[str, Any]:
    params = {
        "mapping_id": spec.mapping_id,
        "project_id": project_id,
        "tenant_id": tenant_id,
        "target_id_column": spec.target_id_column,
        "target_name_column": spec.target_name_column,
        "relationship_type": spec.relationship_type,
        "source_entity_type": spec.source_entity_type,
        "sample_size": max(0, sample_size),
    }
    row = session.execute(
        text(
            """
            SELECT
                count(*)::bigint AS total_rows,
                count(*) FILTER (
                    WHERE COALESCE(relationship_rows.projected_target_id_rows, 0) > 0
                       OR NULLIF(
                           COALESCE(
                               contribution.identity_values ->> :target_id_column,
                               contribution.source_columns ->> :target_id_column
                           ),
                           ''
                       ) IS NOT NULL
                )::bigint AS rows_with_target_id,
                count(*) FILTER (
                    WHERE COALESCE(relationship_rows.projected_target_rows, 0) > 0
                )::bigint AS rows_resolved_by_relationship_contribution,
                count(*) FILTER (
                    WHERE COALESCE(relationship_rows.projected_target_rows, 0) > 0
                      AND COALESCE(relationship_rows.projected_target_id_rows, 0) = 0
                      AND NULLIF(
                          COALESCE(
                              contribution.identity_values ->> :target_id_column,
                              contribution.source_columns ->> :target_id_column
                          ),
                          ''
                      ) IS NULL
                )::bigint AS rows_resolved_by_scoped_unresolved_target,
                count(*) FILTER (
                    WHERE :target_name_column IS NOT NULL
                      AND NULLIF(
                          COALESCE(
                              contribution.source_columns ->> :target_name_column,
                              contribution.identity_values ->> :target_name_column
                          ),
                          ''
                      ) IS NOT NULL
                )::bigint AS rows_with_target_name,
                count(*) FILTER (
                    WHERE :target_name_column IS NOT NULL
                      AND NULLIF(
                          COALESCE(
                              contribution.source_columns ->> :target_name_column,
                              contribution.identity_values ->> :target_name_column
                          ),
                          ''
                      ) IS NOT NULL
                      AND COALESCE(relationship_rows.projected_target_rows, 0) = 0
                      AND NULLIF(
                          COALESCE(
                              contribution.identity_values ->> :target_id_column,
                              contribution.source_columns ->> :target_id_column
                          ),
                          ''
                      ) IS NULL
                )::bigint AS rows_missing_target_id_with_name
            FROM entity_tabular_contributions contribution
            JOIN entities source_entity
              ON source_entity.id = contribution.entity_id
             AND source_entity.project_id = :project_id
             AND source_entity.entity_type = :source_entity_type
            LEFT JOIN identity_relationship_rows_stage relationship_rows
              ON relationship_rows.mapping_id = contribution.mapping_id
             AND relationship_rows.relationship_type = :relationship_type
             AND relationship_rows.row_key = contribution.row_key
            WHERE contribution.mapping_id = :mapping_id
              AND contribution.project_id = :project_id
              AND contribution.relationship_id IS NULL
              AND contribution.entity_id IS NOT NULL
              AND ((:tenant_id IS NULL AND contribution.tenant_id IS NULL)
                   OR contribution.tenant_id = :tenant_id)
            """
        ),
        params,
    ).one()
    missing_with_name = int(row.rows_missing_target_id_with_name or 0)
    samples = []
    if spec.target_name_column is not None and sample_size > 0 and missing_with_name > 0:
        samples = [
            dict(sample)
            for sample in session.execute(
                text(
                    """
                    SELECT
                        contribution.row_key,
                        COALESCE(
                            contribution.source_columns ->> :target_name_column,
                            contribution.identity_values ->> :target_name_column
                        ) AS target_name,
                        contribution.identity_values AS identity_values
                    FROM entity_tabular_contributions contribution
                    JOIN entities source_entity
                      ON source_entity.id = contribution.entity_id
                     AND source_entity.project_id = :project_id
                     AND source_entity.entity_type = :source_entity_type
                    LEFT JOIN identity_relationship_rows_stage relationship_rows
                      ON relationship_rows.mapping_id = contribution.mapping_id
                     AND relationship_rows.relationship_type = :relationship_type
                     AND relationship_rows.row_key = contribution.row_key
                    WHERE contribution.mapping_id = :mapping_id
                      AND contribution.project_id = :project_id
                      AND contribution.relationship_id IS NULL
                      AND contribution.entity_id IS NOT NULL
                      AND ((:tenant_id IS NULL AND contribution.tenant_id IS NULL)
                           OR contribution.tenant_id = :tenant_id)
                      AND NULLIF(
                          COALESCE(
                              contribution.source_columns ->> :target_name_column,
                              contribution.identity_values ->> :target_name_column
                          ),
                          ''
                      ) IS NOT NULL
                      AND COALESCE(relationship_rows.projected_target_rows, 0) = 0
                      AND NULLIF(
                          COALESCE(
                              contribution.identity_values ->> :target_id_column,
                              contribution.source_columns ->> :target_id_column
                          ),
                          ''
                      ) IS NULL
                    ORDER BY contribution.row_key ASC
                    LIMIT :sample_size
                    """
                ),
                params,
            )
            .mappings()
            .all()
        ]
    return {
        "mapping_id": str(spec.mapping_id),
        "datatable_id": str(spec.datatable_id),
        "datatable_name": spec.datatable_name,
        "relationship_type": spec.relationship_type,
        "target_namespace_name": spec.target_namespace_name,
        "target_id_column": spec.target_id_column,
        "target_name_column": spec.target_name_column,
        "total_rows": int(row.total_rows or 0),
        "rows_with_target_id": int(row.rows_with_target_id or 0),
        "rows_resolved_by_relationship_contribution": int(
            row.rows_resolved_by_relationship_contribution or 0
        ),
        "rows_resolved_by_scoped_unresolved_target": int(
            row.rows_resolved_by_scoped_unresolved_target or 0
        ),
        "rows_with_target_name": int(row.rows_with_target_name or 0),
        "rows_missing_target_id_with_name": missing_with_name,
        "missing_identifier_samples": samples,
    }


def _active_mappings(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project: Project,
) -> list[TabularOntologyMapping]:
    stmt = (
        select(TabularOntologyMapping)
        .where(col(TabularOntologyMapping.project_id) == project.id)
        .where(col(TabularOntologyMapping.status) == "active")
    )
    if tenant_id is None:
        stmt = stmt.where(col(TabularOntologyMapping.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(TabularOntologyMapping.tenant_id) == tenant_id)
    return list(session.exec(stmt).all())


def _datatables_by_id(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project: Project,
    datatable_ids: set[uuid.UUID],
) -> dict[uuid.UUID, DataTable]:
    if not datatable_ids:
        return {}
    stmt = (
        select(DataTable)
        .where(col(DataTable.project_id) == project.id)
        .where(col(DataTable.id).in_(datatable_ids))
    )
    if tenant_id is None:
        stmt = stmt.where(col(DataTable.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(DataTable.tenant_id) == tenant_id)
    return {row.id: row for row in session.exec(stmt)}


def _target_namespace_for_relationship(
    relationship: dict[str, Any],
    mappings_by_id: dict[uuid.UUID, TabularOntologyMapping],
) -> str | None:
    raw_target_mapping_id = relationship.get("target_mapping_id")
    if not raw_target_mapping_id:
        return None
    try:
        target_mapping_id = uuid.UUID(str(raw_target_mapping_id))
    except ValueError:
        return None
    target_mapping = mappings_by_id.get(target_mapping_id)
    if target_mapping is None:
        return None
    target_columns = relationship.get("target_identity_columns") or []
    if len(target_columns) != 1 or not isinstance(target_columns[0], str):
        return None
    target_column = target_columns[0]
    for spec in compile_tabular_identifier_claim_specs(dict(target_mapping.mapping_config or {})):
        if spec.column == target_column:
            return spec.namespace_name
    return None


def _target_name_column(
    config: dict[str, Any],
    target_entity_type: str,
    target_id_column: str,
) -> str | None:
    available = _available_source_columns(config)
    prefix = target_id_column.removesuffix("_id")
    candidates = [
        f"{prefix}_name",
        f"{target_entity_type}_name",
        str(config.get("name_column") or ""),
        "display_name",
        "name",
    ]
    for candidate in candidates:
        if candidate and candidate in available:
            return candidate
    return None


def _available_source_columns(config: dict[str, Any]) -> set[str]:
    columns = {
        str(column) for column in config.get("identity_columns") or [] if isinstance(column, str)
    }
    if config.get("name_column"):
        columns.add(str(config["name_column"]))
    for item in config.get("property_mappings") or []:
        if isinstance(item, dict) and item.get("column"):
            columns.add(str(item["column"]))
    return columns


def _ratio(numerator: int, denominator: int) -> float:
    if denominator <= 0:
        return 0.0
    return round(numerator / denominator, 6)
