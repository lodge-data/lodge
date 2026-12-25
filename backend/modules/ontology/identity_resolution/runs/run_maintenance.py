"""Committed maintenance helpers for identity-resolution runs."""

from __future__ import annotations

import uuid
from time import perf_counter

from sqlalchemy import text
from sqlmodel import Session

from backend.core.db.owner_operations import maintenance_connection
from backend.models.knowledge.identity_resolution import EntityResolutionRun
from backend.modules.ontology.identity_resolution.runs.runs import run_contract_resolution
from backend.modules.ontology.identity_resolution.types import ResolutionRunResult

IDENTITY_RESOLUTION_RUN_MAINTENANCE_TABLES = (
    "entity_graph_revision_memberships",
    "entity_resolution_runs",
    "entity_resolution_candidates",
    "entity_resolution_decisions",
)


def run_committed_contract_resolution(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    contract_id: uuid.UUID | None = None,
    entity_type_name: str | None = None,
    actor_id: uuid.UUID | None = None,
    apply_auto_merge: bool = True,
    compile_graph_revision: bool = True,
) -> ResolutionRunResult:
    """Run resolution, commit it, and refresh hot resolution table stats."""

    result = run_contract_resolution(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        contract_id=contract_id,
        entity_type_name=entity_type_name,
        actor_id=actor_id,
        apply_auto_merge=apply_auto_merge,
        compile_graph_revision=compile_graph_revision,
    )
    session.commit()
    record_committed_identity_resolution_run_table_maintenance(
        session,
        run=result.run,
    )
    if result.graph_revision is not None:
        session.refresh(result.graph_revision)
    return result


def record_committed_identity_resolution_run_table_maintenance(
    session: Session,
    *,
    run: EntityResolutionRun,
) -> None:
    """Run table maintenance and record its duration on the completed run."""

    started = perf_counter()
    maintain_committed_identity_resolution_run_tables(session)
    session.refresh(run)
    metadata_json = dict(run.metadata_json or {})
    metadata_json["post_commit_resolution_table_maintenance_sec"] = round(
        perf_counter() - started,
        3,
    )
    run.metadata_json = metadata_json
    session.add(run)
    session.commit()
    session.refresh(run)


def maintain_committed_identity_resolution_run_tables(session: Session) -> None:
    """Vacuum resolution run tables after committed candidate compaction."""

    session.commit()
    # VACUUM needs the table owner and an autocommit connection.
    with maintenance_connection() as connection:
        for table_name in IDENTITY_RESOLUTION_RUN_MAINTENANCE_TABLES:
            connection.execute(text(f"VACUUM (ANALYZE, INDEX_CLEANUP ON) {table_name}"))
