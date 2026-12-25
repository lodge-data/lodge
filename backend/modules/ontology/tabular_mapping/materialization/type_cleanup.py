"""Cleanup stale entities whose source datatable no longer produces their type."""

from __future__ import annotations

import uuid
from collections.abc import Callable

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.branch_visibility import same_scope_sql
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.assets import AssetKind
from backend.modules.ontology.tabular_mapping.materialization.input_writes import (
    prepare_materialization_input_selection,
)
from backend.modules.ontology.tabular_mapping.materialization.merged_member_sources import (
    MergedMemberSources,
)
from backend.modules.ontology.tabular_mapping.materialization.progress import (
    ProgressCallback,
    report_progress,
)
from backend.modules.ontology.tabular_mapping.materialization.stale_output_rows import (
    archive_materialization_entity_ids,
)

STALE_TYPE_ARCHIVE_BATCH_SIZE = 5_000


def archive_stale_type_mismatched_entities(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    tenant_id: uuid.UUID | None,
    merged_sources: MergedMemberSources | None = None,
    progress_callback: ProgressCallback | None = None,
    phase_checkpoint: Callable[[], None] | None = None,
) -> int:
    # Keep the JSON lookup behind the type check: separate WHERE predicates
    # let PostgreSQL detoast every live source entity before excluding its type.
    archived_count = 0
    merged_sources = merged_sources or MergedMemberSources(session, mapping=mapping)
    after = uuid.UUID(int=0)
    report_progress(progress_callback, "archiving_stale_entity_types", 0, None)
    while True:
        prepare_materialization_input_selection(session, "entity")
        row = session.execute(
            text(
                f"""
            WITH active_mapping_types AS (
                SELECT array_agg(
                    DISTINCT jsonb_extract_path_text(active_mapping.mapping_config, 'entity_type')
                ) AS entity_types
                FROM tabular_ontology_mappings active_mapping
                WHERE active_mapping.project_id = :project_id
                  AND ((:tenant_id IS NULL AND active_mapping.tenant_id IS NULL)
                       OR active_mapping.tenant_id = :tenant_id)
                  AND active_mapping.datatable_id = :datatable_uuid
                  AND active_mapping.status = 'active'
                  AND {
                    same_scope_sql(
                        "active_mapping.project_branch_id",
                        ":project_branch_id",
                        left_table="tabular_ontology_mappings",
                    )
                }
            ),
            stale AS (
                SELECT e.id
                FROM entities e
                CROSS JOIN active_mapping_types
                WHERE e.project_id = :project_id
                  AND ((:tenant_id IS NULL AND e.tenant_id IS NULL)
                       OR e.tenant_id = :tenant_id)
                  AND {
                    same_scope_sql(
                        "e.project_branch_id",
                        ":project_branch_id",
                        left_table="entities",
                    )
                }
                  AND e.archived_at IS NULL
                  AND e.id > :after
                  AND e.source_asset_kind = :datatable_kind
                  AND e.source_asset_id = :datatable_uuid
                  AND active_mapping_types.entity_types IS NOT NULL
                  AND CASE WHEN NOT (e.entity_type = ANY(active_mapping_types.entity_types))
                      THEN
                        COALESCE(e.properties->'_tabular'->>'unresolved_target', 'false') != 'true'
                      ELSE false END
                  AND NOT EXISTS (
                      SELECT 1
                      FROM entity_document_contributions document_contribution
                      WHERE document_contribution.entity_id = e.id
                        AND {
                    same_scope_sql(
                        "document_contribution.project_branch_id",
                        ":project_branch_id",
                        left_table="entity_document_contributions",
                    )
                }
                  )
                  AND NOT EXISTS (
                      SELECT 1
                      FROM entity_tabular_contributions other_table_contribution
                      WHERE other_table_contribution.entity_id = e.id
                        AND other_table_contribution.datatable_id != :datatable_uuid
                        AND {
                    same_scope_sql(
                        "other_table_contribution.project_branch_id",
                        ":project_branch_id",
                        left_table="entity_tabular_contributions",
                    )
                }
                  )
                ORDER BY e.id
                FOR UPDATE OF e SKIP LOCKED
                LIMIT :batch_size
            )
            SELECT id FROM stale
            """
            ),
            {
                "project_id": mapping.project_id,
                "tenant_id": tenant_id,
                "project_branch_id": current_project_branch_id(),
                "datatable_uuid": datatable.id,
                "datatable_kind": AssetKind.DATATABLE.value,
                "batch_size": STALE_TYPE_ARCHIVE_BATCH_SIZE,
                "after": after,
            },
        )
        stale_ids = list(row.scalars())
        if not stale_ids:
            return archived_count
        after = stale_ids[-1]
        kept = merged_sources.kept(stale_ids)
        archived_ids = archive_materialization_entity_ids(
            session,
            [entity_id for entity_id in stale_ids if entity_id not in kept],
            project_id=mapping.project_id,
            tenant_id=tenant_id,
        )
        archived_count += len(archived_ids)
        report_progress(
            progress_callback,
            "archiving_stale_entity_types",
            archived_count,
            None,
        )
        if phase_checkpoint is not None:
            phase_checkpoint()
