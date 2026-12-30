"""Bounded row operations used by stale materialization cleanup."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator, Sequence

from sqlalchemy import delete, text, tuple_
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import branch_scope_clause, current_project_branch_id
from backend.core.ontology.branch_visibility import same_scope_sql
from backend.models.base import utcnow
from backend.models.knowledge.entities import ARCHIVE_REASON_SOURCE_REMOVED, EntityRelationship
from backend.models.knowledge.entity_document_contributions import EntityDocumentContribution
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMapping,
)
from backend.modules.ontology.foreign_inbound import (
    SOURCE_ROW_REMOVED_REASON,
    tombstone_archived_with_inbound_links,
)
from backend.modules.ontology.geo.writer import delete_geo_positions_for_entity_ids
from backend.modules.ontology.relationship_contributions.branch_cleanup import (
    record_visible_branch_relationship_deletions,
)
from backend.modules.ontology.tabular_mapping.common import _tenant_filter
from backend.modules.ontology.tabular_mapping.materialization.affected_scope import AffectedRowScope
from backend.modules.ontology.tabular_mapping.materialization.contribution_cleanup import (
    delete_stale_contribution_rows,
)
from backend.modules.ontology.tabular_mapping.materialization.existing_contributions import (
    ExistingContributionCache,
)
from backend.modules.ontology.tabular_mapping.materialization.input_writes import (
    materialization_input_write,
    prepare_materialization_input_selection,
)
from backend.modules.ontology.tabular_mapping.materialization.merged_member_sources import (
    MergedMemberSources,
)
from backend.modules.ontology.tabular_mapping.materialization.progress import (
    ProgressCallback,
    report_progress,
)
from backend.modules.project_branches.copy_on_write_bulk import visible_rows_for_kind

STALE_RELATIONSHIP_SCAN_BATCH_SIZE = 2_000
STALE_ENTITY_ARCHIVE_BATCH_SIZE = 5_000


def archive_materialization_entity_ids(
    session: Session,
    entity_ids: Sequence[uuid.UUID],
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> list[uuid.UUID]:
    """Archive only preselected same-scope entities under fresh input authority.

    Archived entities that other projects link to get a tombstone that says why.
    """
    with materialization_input_write(session, "entity", entity_ids):
        archived = list(
            session.scalars(
                text(
                    "UPDATE entities e SET archived_at=:at, archived_reason=:reason "
                    "WHERE e.id=ANY(CAST(:ids AS uuid[])) AND e.project_id=:p "
                    "AND e.tenant_id IS NOT DISTINCT FROM :t AND "
                    + same_scope_sql("e.project_branch_id", ":b", left_table="entities")
                    + " RETURNING e.id"
                ),
                {
                    "at": utcnow(),
                    "reason": ARCHIVE_REASON_SOURCE_REMOVED,
                    "ids": list(entity_ids),
                    "p": project_id,
                    "t": tenant_id,
                    "b": current_project_branch_id(),
                },
            )
        )
    tombstone_archived_with_inbound_links(
        session, project_id, archived, reason=SOURCE_ROW_REMOVED_REASON
    )
    return archived


def archive_untracked_mapping_entities(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    tenant_id: uuid.UUID | None,
    merged_sources: MergedMemberSources,
    progress_callback: ProgressCallback | None = None,
    phase_checkpoint: Callable[[], None] | None = None,
) -> int:
    """Archive legacy mapping entities that have no durable contribution.

    Releases before entity contributions existed can leave an entity stamped
    with the mapping's indexed source columns but no evidence row from which
    the normal stale-key pass can discover it.  This narrow compatibility pass
    probes that indexed mapping/source scope and touches only true orphans; an
    entity supported by any tabular or document contribution is preserved, its
    own or that of a record merged into it.
    """

    archived_count = 0
    after = uuid.UUID(int=0)
    while True:
        prepare_materialization_input_selection(session, "entity")
        orphan_ids = list(
            session.scalars(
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
                          AND e.archived_at IS NULL
                          AND e.id > :after
                          AND e.entity_type = :entity_type
                          AND e.source_asset_kind = 'datatable'
                          AND e.source_asset_id = :datatable_id
                          AND e.source_mapping_id = :mapping_id
                          AND NOT EXISTS (
                              SELECT 1 FROM entity_tabular_contributions contribution
                              WHERE contribution.entity_id = e.id
                          )
                          AND NOT EXISTS (
                              SELECT 1 FROM entity_document_contributions contribution
                              WHERE contribution.entity_id = e.id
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
                    "entity_type": mapping.mapping_config.get("entity_type"),
                    "datatable_id": datatable.id,
                    "mapping_id": mapping.id,
                    "batch_size": STALE_ENTITY_ARCHIVE_BATCH_SIZE,
                    "after": after,
                },
            )
        )
        if not orphan_ids:
            return archived_count
        after = orphan_ids[-1]
        kept = merged_sources.kept(orphan_ids)
        archived_ids = archive_materialization_entity_ids(
            session,
            [entity_id for entity_id in orphan_ids if entity_id not in kept],
            project_id=mapping.project_id,
            tenant_id=tenant_id,
        )
        archived_count += len(archived_ids)
        delete_geo_positions_for_entity_ids(session, archived_ids)
        report_progress(
            progress_callback,
            "archiving_untracked_mapping_entities",
            archived_count,
            None,
        )
        if phase_checkpoint is not None:
            phase_checkpoint()


def missing_legacy_entity_key_windows(
    existing: ExistingContributionCache,
    seen_entity_keys: set[str],
    *,
    page_size: int = 5_000,
) -> Iterator[list[str]]:
    """Bound the synchronous compatibility lane's incremental stale-key view."""

    page: list[str] = []
    for key in existing:
        if key in seen_entity_keys:
            continue
        page.append(key)
        if len(page) == page_size:
            yield page
            page = []
    if page:
        yield page


def entity_ids_with_other_contributions(
    session: Session,
    *,
    entity_ids: Sequence[uuid.UUID],
    datatable_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    mapping_id: uuid.UUID | None = None,
    affected_scope: AffectedRowScope | None = None,
) -> set[uuid.UUID]:
    """Batch form of :func:`entity_has_other_contributions`.

    Same predicates, grouped: which of these entities have a document
    contribution, a tabular contribution from another datatable, or one from
    another active mapping on this datatable, and must therefore survive this
    mapping's stale cleanup. Mappings that split a table by row filter each see
    the others' rows as missing; only the mapping that listed a row can say it left.
    """

    siblings = list(
        session.scalars(
            _tenant_filter(
                select(col(TabularOntologyMapping.id)).where(
                    col(TabularOntologyMapping.datatable_id) == datatable_id,
                    col(TabularOntologyMapping.id) != mapping_id,
                    col(TabularOntologyMapping.status) == "active",
                    branch_scope_clause(TabularOntologyMapping),
                ),
                TabularOntologyMapping,
                tenant_id,
            )
        )
    )
    protected: set[uuid.UUID] = set()
    for offset in range(0, len(entity_ids), 10_000):
        chunk = list(entity_ids[offset : offset + 10_000])
        doc_stmt = select(col(EntityDocumentContribution.entity_id).distinct()).where(
            col(EntityDocumentContribution.entity_id).in_(chunk)
        )
        doc_stmt = _tenant_filter(doc_stmt, EntityDocumentContribution, tenant_id)
        protected.update(row for (row,) in session.execute(doc_stmt) if row is not None)
        table_stmt = (
            select(col(EntityTabularContribution.entity_id).distinct())
            .where(col(EntityTabularContribution.entity_id).in_(chunk))
            .where(
                (col(EntityTabularContribution.datatable_id) != datatable_id)
                | col(EntityTabularContribution.mapping_id).in_(siblings)
            )
        )
        if affected_scope is not None:
            if mapping_id is None:
                raise ValueError("affected contribution protection requires mapping_id")
            table_stmt = select(col(EntityTabularContribution.entity_id).distinct()).where(
                col(EntityTabularContribution.entity_id).in_(chunk),
                (col(EntityTabularContribution.mapping_id) != mapping_id)
                | ~affected_scope.predicate(col(EntityTabularContribution.row_key)),
            )
        table_stmt = _tenant_filter(table_stmt, EntityTabularContribution, tenant_id)
        protected.update(row for (row,) in session.execute(table_stmt) if row is not None)
    return protected


def entity_has_other_contributions(
    session: Session,
    *,
    entity_id: uuid.UUID,
    datatable_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> bool:
    """Single-entity form of :func:`entity_ids_with_other_contributions` —
    one predicate definition serves both so they cannot drift."""

    return bool(
        entity_ids_with_other_contributions(
            session,
            entity_ids=[entity_id],
            datatable_id=datatable_id,
            tenant_id=tenant_id,
        )
    )


def _relationship_contribution_batches(
    session: Session,
    *,
    project_id: uuid.UUID,
    mapping_ids: list[uuid.UUID],
    affected_scope: AffectedRowScope | None = None,
    tenant_id: uuid.UUID | None,
) -> Iterator[list[tuple[uuid.UUID, str | None, uuid.UUID | None]]]:
    """Page legacy references through the mapping-scoped partial row index.

    Entity contributions cannot name a physical relationship and are excluded
    in SQL. The row/id cursor survives FK nulling when an edge is deleted.
    Branch visibility and affected-row scope remain ORM predicates.
    """

    for mapping_id in dict.fromkeys(mapping_ids):
        after: tuple[str, uuid.UUID] | None = None
        while True:
            stmt = select(
                EntityTabularContribution.id,
                EntityTabularContribution.relationship_key,
                EntityTabularContribution.relationship_id,
                EntityTabularContribution.row_key,
            ).where(
                col(EntityTabularContribution.project_id) == project_id,
                col(EntityTabularContribution.mapping_id) == mapping_id,
                col(EntityTabularContribution.relationship_id).is_not(None),
            )
            if affected_scope is not None:
                stmt = stmt.where(affected_scope.predicate(col(EntityTabularContribution.row_key)))
            if after is not None:
                stmt = stmt.where(
                    tuple_(
                        col(EntityTabularContribution.row_key), col(EntityTabularContribution.id)
                    )
                    > after
                )
            stmt = stmt.order_by(
                col(EntityTabularContribution.row_key), col(EntityTabularContribution.id)
            ).limit(STALE_RELATIONSHIP_SCAN_BATCH_SIZE)
            stmt = _tenant_filter(stmt, EntityTabularContribution, tenant_id)
            rows = session.execute(stmt).all()
            if not rows:
                break
            after = (rows[-1][3], rows[-1][0])
            yield [(row[0], row[1], row[2]) for row in rows]


def delete_legacy_stale_relationship_edges(
    session: Session,
    *,
    datatable: DataTable,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    seen_relationship_keys: set[str],
    seen_relationship_ids: set[uuid.UUID],
    active_run_id: uuid.UUID | None = None,
    active_run_generation: uuid.UUID | None = None,
    mapping_ids: list[uuid.UUID],
    affected_scope: AffectedRowScope | None = None,
    progress_callback: ProgressCallback | None = None,
    phase_checkpoint: Callable[[], None] | None = None,
) -> int:
    if active_run_id is not None:
        from backend.modules.ontology.tabular_mapping.materialization.run_scratch import (
            KIND_RELATIONSHIP_ID,
            KIND_RELATIONSHIP_KEY,
            RunScratch,
        )

        if active_run_generation is None:
            raise ValueError("run-backed relationship cleanup requires a scratch generation")
        scratch = RunScratch(
            session,
            run_id=active_run_id,
            generation=active_run_generation,
        )
    else:
        scratch = None
    scanned = 0
    deleted_count = 0
    if phase_checkpoint is not None:
        phase_checkpoint()
    report_progress(progress_callback, "cleaning_stale_relationship_outputs", 0, None)
    for batch in _relationship_contribution_batches(
        session,
        project_id=project_id,
        mapping_ids=mapping_ids,
        affected_scope=affected_scope,
        tenant_id=tenant_id,
    ):
        active_keys = (
            scratch.has_keys(
                KIND_RELATIONSHIP_KEY,
                (key for _id, key, _relationship_id in batch if key),
            )
            if scratch is not None
            else seen_relationship_keys
        )
        active_ids = (
            scratch.has_keys(
                KIND_RELATIONSHIP_ID,
                (
                    str(relationship_id)
                    for _id, _key, relationship_id in batch
                    if relationship_id is not None
                ),
            )
            if scratch is not None
            else {str(value) for value in seen_relationship_ids}
        )
        stale_ids = {
            relationship_id
            for _, relationship_key, relationship_id in batch
            if relationship_key
            and relationship_id is not None
            and relationship_key not in active_keys
            and str(relationship_id) not in active_ids
        }
        if affected_scope is not None and stale_ids:
            supported = select(col(EntityTabularContribution.relationship_id)).where(
                col(EntityTabularContribution.relationship_id).in_(stale_ids),
                col(EntityTabularContribution.project_id) == project_id,
                col(EntityTabularContribution.tenant_id).is_not_distinct_from(tenant_id),
                (~col(EntityTabularContribution.mapping_id).in_(mapping_ids))
                | ~affected_scope.predicate(col(EntityTabularContribution.row_key)),
            )
            stale_ids.difference_update(session.scalars(supported))
        visible_edges = list(
            visible_rows_for_kind(
                session,
                EntityRelationship,
                list(stale_ids),
                resource_kind="relationship",
            ).values()
        )
        deletable_edges = [
            edge
            for edge in visible_edges
            if edge.project_id == project_id
            and edge.tenant_id == tenant_id
            and (edge.properties or {}).get("_tabular", {}).get("datatable_id") == str(datatable.id)
        ]
        branch_id = current_project_branch_id()
        record_visible_branch_relationship_deletions(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            relationships=deletable_edges,
        )
        physical_ids = {
            edge.id
            for edge in deletable_edges
            if branch_id is None or edge.project_branch_id == branch_id
        }
        if physical_ids:
            with materialization_input_write(session, "relationship", physical_ids):
                deleted_count += len(
                    session.scalars(
                        delete(EntityRelationship)
                        .where(
                            col(EntityRelationship.project_id) == project_id,
                            col(EntityRelationship.id).in_(physical_ids),
                            col(EntityRelationship.tenant_id).is_(None)
                            if tenant_id is None
                            else col(EntityRelationship.tenant_id) == tenant_id,
                        )
                        .returning(col(EntityRelationship.id))
                    ).all()
                )
        # Inherited edges are hidden by the branch deletion ledger, not
        # physically removed from the main branch.
        deleted_count += len({edge.id for edge in deletable_edges} - physical_ids)
        # Bound both pending deletes and the identity map before reading the
        # next window. Scalar contribution rows never enter the identity map.
        session.flush()
        scanned += len(batch)
        report_progress(
            progress_callback,
            "cleaning_stale_relationship_outputs",
            scanned,
            None,
        )
        if phase_checkpoint is not None:
            phase_checkpoint()
    return deleted_count


__all__ = [
    "archive_untracked_mapping_entities",
    "STALE_RELATIONSHIP_SCAN_BATCH_SIZE",
    "delete_legacy_stale_relationship_edges",
    "delete_stale_contribution_rows",
    "entity_has_other_contributions",
    "missing_legacy_entity_key_windows",
]
