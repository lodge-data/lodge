"""Scoped cleanup helpers for committed ontology scale-harness projects."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.models.documents.documents import Document
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.ontology.e2e_scale.storage import STORAGE_FOOTPRINT_TABLES

HARNESS_PROJECT_NAME_PREFIX = "Ontology scale harness "

_DIRECT_PROJECT_TABLES = tuple(
    table_name
    for table_name in STORAGE_FOOTPRINT_TABLES
    if table_name
    not in {
        "asset_edges",
        "network_graph_projection_edges",
        "network_graph_projection_nodes",
        "tabular_relationship_assertions",
    }
)

_EXPLICIT_PROJECT_DELETE_TABLES = (
    "entity_resolution_candidates",
    "entity_graph_revision_memberships",
    "entity_merge_history",
    "entity_resolution_decisions",
    "entity_resolution_runs",
    "entity_document_contributions",
    "entity_identifier_claims",
    "entity_timeseries_property_refs",
    "entity_timeseries_property_definitions",
    "entity_timeseries_source_refs",
    "entity_timeseries_source_ref_coverage",
    "ontology_graph_fact_proposals",
    "ontology_relationship_contributions",
    "entity_tabular_contributions",
    "ontology_property_provenance",
    "ontology_entity_contributions",
    "entity_relationships",
    "network_graph_projections",
    "entity_resolution_contracts",
    "entity_profiles",
    "entities",
    "ontology_projection_runs",
)

_PROJECT_ASSET_EDGE_FILTER = """
(
  (upstream_kind = 'entity' AND EXISTS (
    SELECT 1 FROM entities owned WHERE owned.project_id = :project_id
      AND owned.id = asset_edges.upstream_id
  ))
  OR (downstream_kind = 'entity' AND EXISTS (
    SELECT 1 FROM entities owned WHERE owned.project_id = :project_id
      AND owned.id = asset_edges.downstream_id
  ))
  OR (upstream_kind = 'datatable' AND EXISTS (
    SELECT 1 FROM data_tables owned WHERE owned.project_id = :project_id
      AND owned.id = asset_edges.upstream_id
  ))
  OR (downstream_kind = 'datatable' AND EXISTS (
    SELECT 1 FROM data_tables owned WHERE owned.project_id = :project_id
      AND owned.id = asset_edges.downstream_id
  ))
  OR (upstream_kind = 'document' AND EXISTS (
    SELECT 1 FROM documents owned WHERE owned.project_id = :project_id
      AND owned.id = asset_edges.upstream_id
  ))
  OR (downstream_kind = 'document' AND EXISTS (
    SELECT 1 FROM documents owned WHERE owned.project_id = :project_id
      AND owned.id = asset_edges.downstream_id
  ))
  OR (upstream_kind = 'network_graph_projection' AND EXISTS (
    SELECT 1 FROM network_graph_projections owned WHERE owned.project_id = :project_id
      AND owned.id = asset_edges.upstream_id
  ))
  OR (downstream_kind = 'network_graph_projection' AND EXISTS (
    SELECT 1 FROM network_graph_projections owned WHERE owned.project_id = :project_id
      AND owned.id = asset_edges.downstream_id
  ))
)
"""


@dataclass(frozen=True, slots=True)
class HarnessProjectCleanupOptions:
    apply: bool = False
    project_ids: tuple[uuid.UUID, ...] = ()
    name_prefix: str = HARNESS_PROJECT_NAME_PREFIX
    limit: int | None = None
    include_counts: bool = True


def ontology_harness_project_cleanup_report(
    session: Session,
    *,
    options: HarnessProjectCleanupOptions,
) -> dict[str, Any]:
    from backend.core.project_branches.namespace import assert_main_branch_external_mutation

    if options.apply:
        assert_main_branch_external_mutation("ontology harness project cleanup")
    projects = list(_selected_harness_projects(session, options=options))
    before_database_bytes = _database_size(session)
    project_payloads = [_project_payload(session, project, options=options) for project in projects]
    deleted_project_ids: list[str] = []
    if options.apply:
        for project in projects:
            _delete_project_harness_artifacts(session, project)
            deleted_project_ids.append(str(project.id))
        session.commit()
        after_database_bytes = _database_size(session)
    else:
        session.rollback()
        after_database_bytes = None
    return {
        "options": {
            "apply": options.apply,
            "project_ids": [str(project_id) for project_id in options.project_ids],
            "name_prefix": options.name_prefix,
            "limit": options.limit,
            "include_counts": options.include_counts,
        },
        "database_bytes_before": before_database_bytes,
        "database_bytes_after": after_database_bytes,
        "projects": project_payloads,
        "deleted_project_ids": deleted_project_ids,
    }


def _selected_harness_projects(
    session: Session,
    *,
    options: HarnessProjectCleanupOptions,
) -> list[Project]:
    name_prefix = options.name_prefix
    if not name_prefix.strip():
        raise ValueError("name_prefix must be non-empty")
    if not name_prefix.startswith(HARNESS_PROJECT_NAME_PREFIX):
        raise ValueError(f"name_prefix must start with {HARNESS_PROJECT_NAME_PREFIX!r}")
    stmt = select(Project).where(col(Project.name).startswith(name_prefix))
    if options.project_ids:
        stmt = stmt.where(col(Project.id).in_(list(options.project_ids)))
    stmt = stmt.order_by(col(Project.created_at).asc(), col(Project.id).asc())
    if options.limit is not None:
        if options.limit < 0:
            raise ValueError("limit must be non-negative")
        stmt = stmt.limit(options.limit)
    return list(session.exec(stmt).all())


def _project_payload(
    session: Session,
    project: Project,
    *,
    options: HarnessProjectCleanupOptions,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "id": str(project.id),
        "name": project.name,
        "tenant_id": str(project.tenant_id) if project.tenant_id is not None else None,
        "created_at": project.created_at.isoformat() if project.created_at else None,
    }
    if options.include_counts:
        payload["row_counts"] = _project_row_counts(session, project_id=project.id)
    return payload


def _project_row_counts(session: Session, *, project_id: uuid.UUID) -> dict[str, int]:
    counts = {
        table_name: _count_direct_project_rows(
            session, table_name=table_name, project_id=project_id
        )
        for table_name in _DIRECT_PROJECT_TABLES
    }
    counts["tabular_relationship_assertions"] = _count_compact_relationship_assertions(
        session,
        project_id=project_id,
    )
    counts["asset_edges"] = _count_project_asset_edges(session, project_id=project_id)
    counts["network_graph_projection_nodes"] = _count_network_projection_child_rows(
        session,
        table_name="network_graph_projection_nodes",
        project_id=project_id,
    )
    counts["network_graph_projection_edges"] = _count_network_projection_child_rows(
        session,
        table_name="network_graph_projection_edges",
        project_id=project_id,
    )
    return counts


def _delete_project_harness_artifacts(session: Session, project: Project) -> None:
    from backend.core.tables.iceberg.writer import drop_datatable_table
    from backend.models.tables.data_tables import STORAGE_FORMAT_ICEBERG
    from backend.modules.object_storage.cleanup import purge_blob_keys

    blob_keys = _project_blob_keys(session, project_id=project.id)
    if blob_keys:
        purge_blob_keys(blob_keys)
    # Iceberg rows live in the catalog warehouse, not archived_parquet_key —
    # drop the catalog tables so the harness doesn't orphan warehouse data
    # (mirrors the production project-delete path).
    iceberg_dts = session.exec(
        select(DataTable)
        .where(col(DataTable.project_id) == project.id)
        .where(col(DataTable.storage_format) == STORAGE_FORMAT_ICEBERG)
    ).all()
    for iceberg_dt in iceberg_dts:
        drop_datatable_table(iceberg_dt)
    session.execute(
        text(f"DELETE FROM asset_edges WHERE {_PROJECT_ASSET_EDGE_FILTER}"),
        {"project_id": project.id},
    )
    _delete_network_projection_children(session, project_id=project.id)
    session.execute(
        text(
            """
            DELETE FROM tabular_relationship_assertions assertion
            USING entity_tabular_contributions source_row
            WHERE source_row.id = assertion.entity_tabular_contribution_id
              AND source_row.project_id = :project_id
            """
        ),
        {"project_id": project.id},
    )
    for table_name in _EXPLICIT_PROJECT_DELETE_TABLES:
        _delete_direct_project_rows(session, table_name=table_name, project_id=project.id)
    session.execute(text("DELETE FROM projects WHERE id = :project_id"), {"project_id": project.id})


def _project_blob_keys(session: Session, *, project_id: uuid.UUID) -> list[str]:
    from backend.models.knowledge.hive_raw_envelopes import HiveRawEnvelope

    document_keys = list(
        session.exec(
            select(Document.original_blob_key)
            .where(col(Document.project_id) == project_id)
            .where(col(Document.original_blob_key).is_not(None))
        ).all()
    )
    datatable_keys = list(
        session.exec(
            select(DataTable.archived_parquet_key)
            .where(col(DataTable.project_id) == project_id)
            .where(col(DataTable.archived_parquet_key).is_not(None))
        ).all()
    )
    raw_envelope_keys = list(
        session.exec(
            select(HiveRawEnvelope.blob_key).where(col(HiveRawEnvelope.project_id) == project_id)
        ).all()
    )
    return [str(key) for key in (*document_keys, *datatable_keys, *raw_envelope_keys) if key]


def _database_size(session: Session) -> int:
    return int(
        session.execute(text("SELECT pg_database_size(current_database())::bigint")).scalar_one()
        or 0
    )


def _count_direct_project_rows(
    session: Session,
    *,
    table_name: str,
    project_id: uuid.UUID,
) -> int:
    if table_name not in _DIRECT_PROJECT_TABLES:
        raise ValueError(f"unsupported direct project table: {table_name!r}")
    return int(
        session.execute(
            text(f"SELECT count(*)::bigint FROM {table_name} WHERE project_id = :project_id"),
            {"project_id": project_id},
        ).scalar_one()
        or 0
    )


def _count_project_asset_edges(session: Session, *, project_id: uuid.UUID) -> int:
    return int(
        session.execute(
            text(f"SELECT count(*)::bigint FROM asset_edges WHERE {_PROJECT_ASSET_EDGE_FILTER}"),
            {"project_id": project_id},
        ).scalar_one()
        or 0
    )


def _count_compact_relationship_assertions(
    session: Session,
    *,
    project_id: uuid.UUID,
) -> int:
    return int(
        session.execute(
            text(
                """
                SELECT count(*)::bigint
                FROM tabular_relationship_assertions assertion
                JOIN entity_tabular_contributions source_row
                  ON source_row.id = assertion.entity_tabular_contribution_id
                WHERE source_row.project_id = :project_id
                """
            ),
            {"project_id": project_id},
        ).scalar_one()
        or 0
    )


def _count_network_projection_child_rows(
    session: Session,
    *,
    table_name: str,
    project_id: uuid.UUID,
) -> int:
    if table_name not in {"network_graph_projection_nodes", "network_graph_projection_edges"}:
        raise ValueError(f"unsupported network projection child table: {table_name!r}")
    return int(
        session.execute(
            text(
                f"""
                SELECT count(*)::bigint
                FROM {table_name} child
                JOIN network_graph_projections projection
                  ON projection.id = child.projection_id
                WHERE projection.project_id = :project_id
                """
            ),
            {"project_id": project_id},
        ).scalar_one()
        or 0
    )


def _delete_network_projection_children(session: Session, *, project_id: uuid.UUID) -> None:
    for table_name in ("network_graph_projection_edges", "network_graph_projection_nodes"):
        session.execute(
            text(
                f"""
                DELETE FROM {table_name} child
                USING network_graph_projections projection
                WHERE projection.id = child.projection_id
                  AND projection.project_id = :project_id
                """
            ),
            {"project_id": project_id},
        )


def _delete_direct_project_rows(
    session: Session,
    *,
    table_name: str,
    project_id: uuid.UUID,
) -> None:
    if table_name not in _EXPLICIT_PROJECT_DELETE_TABLES:
        raise ValueError(f"unsupported explicit project delete table: {table_name!r}")
    session.execute(
        text(f"DELETE FROM {table_name} WHERE project_id = :project_id"),
        {"project_id": project_id},
    )


__all__ = [
    "HARNESS_PROJECT_NAME_PREFIX",
    "HarnessProjectCleanupOptions",
    "ontology_harness_project_cleanup_report",
]
