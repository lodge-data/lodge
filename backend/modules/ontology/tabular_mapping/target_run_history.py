"""Materialization history backing a visible relationship target mapping."""

from __future__ import annotations

from sqlalchemy import or_
from sqlmodel import Session, col, select
from sqlmodel.sql.expression import SelectOfScalar

from backend.core.ontology.branch_scope import current_project_branch_id, selected_branch_scope
from backend.core.ontology.branch_visibility import is_main_owned
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)


def _runs(mapping: TabularOntologyMapping) -> SelectOfScalar[TabularOntologyMaterializationRun]:
    Run = TabularOntologyMaterializationRun
    return (
        select(Run)
        .where(
            col(Run.mapping_id) == mapping.id,
            col(Run.datatable_id) == mapping.datatable_id,
            col(Run.project_id) == mapping.project_id,
            col(Run.tenant_id).is_not_distinct_from(mapping.tenant_id),
        )
        .order_by(col(Run.created_at).desc(), col(Run.id).desc())
        .limit(1)
    )


def latest_started_target_run(
    session: Session, mapping: TabularOntologyMapping, *, require_snapshot: bool = False
) -> TabularOntologyMaterializationRun | None:
    """Prefer the current checkout's history. An inherited mapping can use Main's."""
    Run = TabularOntologyMaterializationRun
    query = _runs(mapping).where(or_(col(Run.attempt_count) > 0, col(Run.status) != "queued"))
    if require_snapshot:
        query = query.where(col(Run.source_transaction_id).is_not(None))
    latest = session.scalars(query).first()
    if (
        latest is not None
        or current_project_branch_id() is None
        or not is_main_owned(mapping, session)
    ):
        return latest
    with selected_branch_scope(None):
        return session.scalars(query).first()


def completed_target_snapshot_run(
    session: Session, mapping: TabularOntologyMapping
) -> TabularOntologyMaterializationRun | None:
    """Accept an interrupted attempt only if its exact snapshot already completed."""
    latest = latest_started_target_run(session, mapping, require_snapshot=True)
    if latest is None or latest.status == "completed":
        return latest
    Run = TabularOntologyMaterializationRun
    with selected_branch_scope(latest.project_branch_id):
        completed = session.scalars(
            _runs(mapping).where(
                col(Run.source_transaction_id).is_not(None), col(Run.status) == "completed"
            )
        ).first()
    if (
        completed is None
        or latest.source_transaction_id != completed.source_transaction_id
        or latest.schema_fingerprint != completed.schema_fingerprint
    ):
        # Foreign-project callers may see these IDs but not target contents.
        raise ValueError(
            f"Relationship target mapping {mapping.id} needs a successful "
            "materialization before its source snapshot and identity types can be used. "
            f"Its latest run {latest.id} has not completed."
        )
    return completed
