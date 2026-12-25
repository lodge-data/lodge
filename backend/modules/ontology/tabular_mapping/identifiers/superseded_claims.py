"""Revoke the identifier claims of mapping versions a successful run replaced."""

from __future__ import annotations

import uuid
from collections.abc import Callable

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.branch_visibility import branch_owned_sql, main_owned_sql
from backend.models.base import utcnow
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.identity_resolution.types import _normalize_key
from backend.modules.ontology.tabular_mapping.materialization.planner_hints import (
    bitmap_heap_reads,
)
from backend.modules.ontology.tabular_mapping.materialization.progress import (
    ProgressCallback,
    report_progress,
)
from backend.modules.ontology.tabular_mapping.replacement import replaced_chain


def revoke_source_defined_claims_from_superseded_mappings(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    datatable_id: uuid.UUID,
    current_mapping_id: uuid.UUID,
    entity_type_name: str,
    page_size: int = 5_000,
    checkpoint: Callable[[], None] | None = None,
    progress_callback: ProgressCallback | None = None,
) -> int:
    """Revoke identifier claims replaced by a successful mapping version.

    Superseded versions are this table's earlier versions of the entity type
    plus any mapping the current one declares it replaces on another table.
    Each superseded version's claims are located through the cleanup index and
    revoked in physical-order pages (a bitmap read, then the update by row
    location), so a page costs one prefetched pass over its pages instead of
    one cold random read per claim. Every page is fenced by the checkpoint.
    """

    if page_size <= 0:
        raise ValueError("page_size must be positive")
    revoked_at = utcnow()
    project_branch_id = current_project_branch_id()
    tenant_filter = "tenant_id IS NULL" if tenant_id is None else "tenant_id = :tenant_id"

    def branch_filter(alias: str, table: str) -> str:
        if project_branch_id is None:
            return main_owned_sql(alias, table=table)
        return branch_owned_sql(alias, table=table)

    params = {
        "tenant_id": tenant_id,
        "project_id": project_id,
        "project_branch_id": project_branch_id,
        "datatable_id": datatable_id,
        "current_mapping_id": current_mapping_id,
        "entity_type_name": _normalize_key(entity_type_name),
        "revoked_at": revoked_at,
        "page_size": page_size,
    }
    predecessors = list(
        session.execute(
            text(
                f"""
                SELECT predecessor.id::text
                FROM tabular_ontology_mappings predecessor
                WHERE predecessor.project_id = :project_id
                  AND predecessor.{tenant_filter}
                  AND predecessor.datatable_id = :datatable_id
                  AND predecessor.id != :current_mapping_id
                  AND predecessor.status = 'superseded'
                  AND {branch_filter("predecessor", "tabular_ontology_mappings")}
                  AND predecessor.mapping_config->>'entity_type' = :entity_type_name
                ORDER BY predecessor.version, predecessor.id
                """
            ),
            params,
        ).scalars()
    )
    current_mapping = session.get(TabularOntologyMapping, current_mapping_id)
    if current_mapping is not None:
        # A declared replacement on another table is a superseded version too.
        replaced = [str(item) for item in replaced_chain(session, current_mapping).mapping_ids]
        predecessors = list(dict.fromkeys([*predecessors, *replaced]))
    candidate_sql = f"""
        SELECT candidate.ctid
        FROM entity_identifier_claims candidate
        WHERE candidate.project_id = :project_id
          AND candidate.{tenant_filter}
          AND {branch_filter("candidate", "entity_identifier_claims")}
          AND candidate.entity_type_name = :entity_type_name
          AND candidate.revoked_at IS NULL
          AND candidate.metadata_json->>'source' IN (
              'tabular_mapping.identity_resolution',
              'tabular_mapping.identity_resolution.backfill'
          )
          AND candidate.metadata_json->>'mapping_id' = :mapping_id
    """
    if checkpoint is None:
        preflight = text(f"SELECT count(*) FROM ({candidate_sql} LIMIT :page_size) candidates")
        for mapping_id in predecessors:
            if (
                int(
                    session.execute(
                        preflight,
                        {**params, "mapping_id": mapping_id, "page_size": page_size + 1},
                    ).scalar_one()
                )
                > page_size
            ):
                raise RuntimeError(
                    "superseded identifier claims exceed one page; "
                    "use the queued materialization path with a fenced checkpoint"
                )
    statement = text(
        f"""
        UPDATE entity_identifier_claims claim
           SET revoked_at = :revoked_at,
               updated_at = :revoked_at,
               metadata_json = claim.metadata_json || jsonb_build_object(
                   'revoked_reason',
                   'superseded_tabular_mapping_version'
               )
         WHERE claim.ctid = ANY(ARRAY(
               {candidate_sql}
               FOR UPDATE OF candidate SKIP LOCKED
               LIMIT :page_size
         ))
        RETURNING claim.id
        """
    )
    revoked = 0
    report_progress(progress_callback, "identifier_claim_cleanup", revoked, None)
    for mapping_id in predecessors:
        while True:
            with bitmap_heap_reads(session):
                page_count = len(
                    session.execute(statement, {**params, "mapping_id": mapping_id}).fetchall()
                )
            if page_count == 0:
                break
            revoked += page_count
            session.flush()
            report_progress(progress_callback, "identifier_claim_cleanup", revoked, None)
            if checkpoint is None:
                return revoked
            checkpoint()
    return revoked


__all__ = ["revoke_source_defined_claims_from_superseded_mappings"]
