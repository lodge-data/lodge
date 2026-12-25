"""Stable relationship-dependency fingerprints for materialization reuse."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func
from sqlalchemy import select as sa_select
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import branch_scope_clause, current_project_branch_id
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.models.tables.tabular_ontology_schemas import (
    UNCHANGED_INPUT_OF_OPTION,
    kept_origin,
)
from backend.modules.ontology.tabular_mapping.materialization.target_mapping_lookup import (
    resolved_mapping_dependency_ids,
)


def relationship_dependency_fingerprint(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
) -> list[dict[str, Any]]:
    """Snapshot every target mapping/run that can affect relationship output."""

    from backend.modules.ontology.projection.materialization_baseline import (
        not_superseded_attempt,
    )

    dependency_ids = resolved_mapping_dependency_ids(
        session, mapping=mapping, project_branch_id=current_project_branch_id()
    )
    if not dependency_ids:
        return []
    dependencies = session.exec(
        select(TabularOntologyMapping).where(
            col(TabularOntologyMapping.id).in_(dependency_ids),
            TabularOntologyMapping.project_id == mapping.project_id,
            TabularOntologyMapping.tenant_id == mapping.tenant_id,
            branch_scope_clause(TabularOntologyMapping),
        )
    ).all()
    ranked_runs = (
        select(TabularOntologyMaterializationRun)
        .with_only_columns(
            col(TabularOntologyMaterializationRun.mapping_id).label("mapping_id"),
            col(TabularOntologyMaterializationRun.id).label("run_id"),
            col(TabularOntologyMaterializationRun.status).label("status"),
            col(TabularOntologyMaterializationRun.source_transaction_id).label(
                "source_transaction_id"
            ),
            # Only the kept-load pointer, not the whole options document.
            col(TabularOntologyMaterializationRun.execution_options)[
                UNCHANGED_INPUT_OF_OPTION
            ].label("unchanged_input_of"),
            func.row_number()
            .over(
                partition_by=col(TabularOntologyMaterializationRun.mapping_id),
                order_by=(
                    col(TabularOntologyMaterializationRun.created_at).desc(),
                    col(TabularOntologyMaterializationRun.id).desc(),
                ),
            )
            .label("generation_rank"),
        )
        .where(
            col(TabularOntologyMaterializationRun.mapping_id).in_(dependency_ids),
            col(TabularOntologyMaterializationRun.project_id) == mapping.project_id,
            col(TabularOntologyMaterializationRun.tenant_id) == mapping.tenant_id,
            branch_scope_clause(TabularOntologyMaterializationRun),
            not_superseded_attempt(),
        )
        .subquery()
    )
    latest_run_by_mapping = {
        row.mapping_id: row
        for row in session.execute(
            # sqlmodel's typed select stops at four columns.
            sa_select(
                ranked_runs.c.mapping_id,
                ranked_runs.c.run_id,
                ranked_runs.c.status,
                ranked_runs.c.source_transaction_id,
                ranked_runs.c.unchanged_input_of,
            ).where(ranked_runs.c.generation_rank == 1)
        )
    }
    dependency_by_id = {dependency.id: dependency for dependency in dependencies}
    fingerprint: list[dict[str, Any]] = []
    for dependency_id in dependency_ids:
        dependency = dependency_by_id.get(dependency_id)
        latest_run = latest_run_by_mapping.get(dependency_id)
        run_id, source_transaction_id = output_generation(latest_run)
        fingerprint.append(
            {
                "mapping_id": str(dependency_id),
                "mapping_schema_fingerprint": (
                    dependency.schema_fingerprint if dependency is not None else None
                ),
                "mapping_updated_at": (
                    _as_utc(dependency.updated_at).isoformat() if dependency is not None else None
                ),
                "latest_run_id": run_id,
                "latest_run_status": latest_run.status if latest_run is not None else None,
                "latest_source_transaction_id": source_transaction_id,
            }
        )
    return fingerprint


def output_generation(latest_run: Any) -> tuple[str | None, str | None]:
    """The run and source a dependency's current outputs came from.

    A run that kept an earlier load's results wrote nothing, so the target
    entities a relationship resolves against are still that load's.
    """

    if latest_run is None:
        return None, None
    kept = kept_origin({UNCHANGED_INPUT_OF_OPTION: latest_run.unchanged_input_of})
    if kept is not None:
        return str(kept["run_id"]), kept.get("source_transaction_id")
    source = latest_run.source_transaction_id
    return str(latest_run.run_id), str(source) if source is not None else None


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


__all__ = ["output_generation", "relationship_dependency_fingerprint"]
