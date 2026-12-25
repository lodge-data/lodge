"""Archive the entities a mapping's predecessors produced that it no longer claims."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Sequence

from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import branch_scope_clause, current_project_branch_id
from backend.core.ontology.branch_visibility import same_scope_sql
from backend.models.base import utcnow
from backend.models.knowledge.entities import ARCHIVE_REASON_SOURCE_REMOVED, Entity
from backend.models.knowledge.entity_document_contributions import EntityDocumentContribution
from backend.models.project_branches import ProjectBranchChange
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.foreign_inbound import (
    SOURCE_ROW_REMOVED_REASON,
    tombstone_archived_with_inbound_links,
)
from backend.modules.ontology.geo.writer import delete_geo_positions_for_entity_ids
from backend.modules.ontology.operations.object_state import ensure_branch_entities
from backend.modules.ontology.resolution.helpers import (
    supersede_open_decisions_for_inactivated_entities,
)
from backend.modules.ontology.tabular_mapping.common import MappingValidation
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
    STALE_ENTITY_ARCHIVE_BATCH_SIZE,
    archive_materialization_entity_ids,
)
from backend.modules.project_branches.copy_on_write_bulk import visible_rows_for_kind


def archive_stale_orphan_entities(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    validation: MappingValidation,
    tenant_id: uuid.UUID | None,
    run: TabularOntologyMaterializationRun,
    predecessor_mapping_ids: list[uuid.UUID],
    replaced_datatable_ids: Sequence[uuid.UUID] = (),
    merged_sources: MergedMemberSources | None = None,
    progress_callback: ProgressCallback | None = None,
    phase_checkpoint: Callable[[], None] | None = None,
) -> int:
    """Archive a predecessor's entities that this mapping's rows did not claim.

    Predecessors live on this table, or on the tables of the mappings this one
    declares it replaces (``replaced_datatable_ids``). Contributions from those
    tables are the predecessors' own evidence; any other table's contribution
    still keeps the entity live.

    Claimed means a contribution from this mapping, whichever run wrote it: an
    entity taken over from the predecessor and unchanged since keeps the stamp
    of the run that last changed it (see ``existing_entity_updates``), so a
    later run -- a forced rebuild in particular -- has no contribution of its
    own for it. Keying on the current run archived every taken-over entity.
    Rows that vanished are handled before this pass, by the stale-key archive.
    """
    merged_sources = merged_sources or MergedMemberSources(session, mapping=mapping)
    if current_project_branch_id() is not None:
        return _archive_branch_orphans(
            session,
            mapping=mapping,
            validation=validation,
            tenant_id=tenant_id,
            source_datatable_ids=[datatable.id, *replaced_datatable_ids],
            predecessor_mapping_ids=predecessor_mapping_ids,
            merged_sources=merged_sources,
            progress_callback=progress_callback,
            phase_checkpoint=phase_checkpoint,
        )
    archived_count = 0
    after = uuid.UUID(int=0)
    source_datatable_ids = [datatable.id, *replaced_datatable_ids]
    report_progress(progress_callback, "archiving_stale_entities", 0, None)
    while True:
        prepare_materialization_input_selection(session, "entity")
        row = session.execute(
            text(
                f"""
            WITH stale AS (
                SELECT e.id
                FROM entities e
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
                  AND e.entity_type = :entity_type
                  AND e.archived_at IS NULL
                  AND e.id > :after
                  AND e.properties->'_tabular'->>'datatable_id' = ANY(:source_datatable_ids)
                  AND e.properties->'_tabular'->>'mapping_id' = ANY(:source_mapping_ids)
                  AND NOT EXISTS (
                      SELECT 1
                      FROM entity_tabular_contributions current_contribution
                      WHERE current_contribution.entity_id = e.id
                        AND current_contribution.mapping_id = :mapping_id
                  )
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
                        AND other_table_contribution.datatable_id
                            <> ALL(CAST(:source_datatable_uuids AS uuid[]))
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
                "entity_type": validation.entity_type,
                "source_datatable_ids": [str(item) for item in source_datatable_ids],
                "source_datatable_uuids": source_datatable_ids,
                "source_mapping_ids": [str(item) for item in predecessor_mapping_ids],
                "mapping_id": mapping.id,
                "batch_size": STALE_ENTITY_ARCHIVE_BATCH_SIZE,
                "after": after,
            },
        )
        stale_ids = list(row.scalars())
        if not stale_ids:
            break
        after = stale_ids[-1]
        kept = merged_sources.kept(stale_ids, replaced_datatable_ids=replaced_datatable_ids)
        archived_entity_ids = archive_materialization_entity_ids(
            session,
            [entity_id for entity_id in stale_ids if entity_id not in kept],
            project_id=mapping.project_id,
            tenant_id=tenant_id,
        )
        delete_geo_positions_for_entity_ids(session, archived_entity_ids)
        archived_count += len(archived_entity_ids)
        report_progress(
            progress_callback,
            "archiving_stale_entities",
            archived_count,
            None,
        )
        if phase_checkpoint is not None:
            phase_checkpoint()
    for left in merged_sources.left_by_replaced(
        predecessor_mapping_ids, replaced_datatable_ids=replaced_datatable_ids
    ):
        archived_entity_ids = archive_materialization_entity_ids(
            session, left, project_id=mapping.project_id, tenant_id=tenant_id
        )
        delete_geo_positions_for_entity_ids(session, archived_entity_ids)
        archived_count += len(archived_entity_ids)
        if phase_checkpoint is not None:
            phase_checkpoint()
    return archived_count


def _archive_branch_orphans(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    validation: MappingValidation,
    tenant_id: uuid.UUID | None,
    source_datatable_ids: Sequence[uuid.UUID],
    predecessor_mapping_ids: list[uuid.UUID],
    merged_sources: MergedMemberSources,
    progress_callback: ProgressCallback | None,
    phase_checkpoint: Callable[[], None] | None,
) -> int:
    """Archive inherited predecessor rows through branch working copies."""
    branch_id = current_project_branch_id()
    changes = session.exec(
        select(ProjectBranchChange)
        .where(
            col(ProjectBranchChange.branch_id) == branch_id,
            col(ProjectBranchChange.resource_id).in_(predecessor_mapping_ids),
            col(ProjectBranchChange.resource_kind) == AssetKind.TABULAR_ONTOLOGY_MAPPING.value,
        )
        .execution_options(include_all_project_branches=True)
    ).all()
    source_mapping_ids = set(predecessor_mapping_ids) | {c.logical_resource_id for c in changes}
    after: uuid.UUID | None = None
    archived = 0
    while True:
        stmt = (
            select(Entity)
            .where(
                col(Entity.project_id) == mapping.project_id,
                col(Entity.tenant_id).is_not_distinct_from(tenant_id),
                col(Entity.entity_type) == validation.entity_type,
                col(Entity.archived_at).is_(None),
                col(Entity.source_mapping_id).in_(source_mapping_ids),
                col(Entity.source_asset_id).in_(source_datatable_ids),
                branch_scope_clause(Entity),
            )
            .order_by(col(Entity.id))
            .limit(STALE_ENTITY_ARCHIVE_BATCH_SIZE)
        )
        if after is not None:
            stmt = stmt.where(col(Entity.id) > after)
        entities = list(session.scalars(stmt))
        if not entities:
            break
        after = entities[-1].id
        entity_ids = [entity.id for entity in entities]
        entity_changes = session.exec(
            select(ProjectBranchChange)
            .where(
                col(ProjectBranchChange.branch_id) == branch_id,
                col(ProjectBranchChange.resource_kind) == AssetKind.ENTITY.value,
                col(ProjectBranchChange.resource_id).in_(entity_ids),
            )
            .execution_options(include_all_project_branches=True)
        ).all()
        logical_by_id = {c.resource_id: c.logical_resource_id for c in entity_changes}
        all_ids = set(entity_ids) | set(logical_by_id.values())
        docs = set(
            session.scalars(
                select(col(EntityDocumentContribution.entity_id)).where(
                    col(EntityDocumentContribution.entity_id).in_(all_ids),
                    col(EntityDocumentContribution.tenant_id).is_not_distinct_from(tenant_id),
                    branch_scope_clause(EntityDocumentContribution),
                )
            )
        )
        tables = set(
            session.scalars(
                select(col(EntityTabularContribution.entity_id)).where(
                    col(EntityTabularContribution.entity_id).in_(all_ids),
                    col(EntityTabularContribution.tenant_id).is_not_distinct_from(tenant_id),
                    branch_scope_clause(EntityTabularContribution),
                    (col(EntityTabularContribution.mapping_id) == mapping.id)
                    | col(EntityTabularContribution.datatable_id).not_in(source_datatable_ids),
                )
            )
        )
        merged = merged_sources.kept(
            sorted(all_ids, key=str), replaced_datatable_ids=source_datatable_ids
        )
        protected = docs | tables | merged
        archived += _archive_branch_entities(
            session,
            mapping,
            [
                entity
                for entity in entities
                if entity.id not in protected and logical_by_id.get(entity.id) not in protected
            ],
        )
        report_progress(progress_callback, "archiving_stale_entities", archived, None)
        if phase_checkpoint is not None:
            phase_checkpoint()
    for left in merged_sources.left_by_replaced(
        sorted(source_mapping_ids, key=str), replaced_datatable_ids=source_datatable_ids
    ):
        visible = visible_rows_for_kind(session, Entity, left, resource_kind="entity")
        archived += _archive_branch_entities(
            session, mapping, [row for row in visible.values() if row.archived_at is None]
        )
        if phase_checkpoint is not None:
            phase_checkpoint()
    return archived


def _archive_branch_entities(
    session: Session, mapping: TabularOntologyMapping, entities: list[Entity]
) -> int:
    writable = ensure_branch_entities(session, entities)
    for entity in writable:
        entity.archived_at = utcnow()
        entity.archived_reason = ARCHIVE_REASON_SOURCE_REMOVED
        session.add(entity)
    session.flush()
    archived_ids = [entity.id for entity in writable]
    supersede_open_decisions_for_inactivated_entities(
        session,
        entity_ids=archived_ids,
        note="superseded because the entity was removed by materialization cleanup",
    )
    delete_geo_positions_for_entity_ids(session, archived_ids)
    tombstone_archived_with_inbound_links(
        session, mapping.project_id, archived_ids, reason=SOURCE_ROW_REMOVED_REASON
    )
    return len(writable)


__all__ = ["archive_stale_orphan_entities"]
