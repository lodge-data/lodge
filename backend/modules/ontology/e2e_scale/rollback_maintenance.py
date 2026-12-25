"""Post-rollback storage cleanup for ontology scale harness runs."""

from __future__ import annotations

from typing import Any

from sqlmodel import Session

from backend.modules.ontology.e2e_scale.storage import (
    reindex_storage_footprint_tables,
    storage_footprint,
    vacuum_analyze_storage_footprint_tables,
)


def run_post_rollback_storage_maintenance(session: Session) -> dict[str, Any]:
    before = storage_footprint(session)
    before_findings = list(before.get("health_findings") or [])
    vacuum_tables = _finding_tables(
        before_findings,
        metrics={"estimated_dead_row_ratio"},
    )
    initial_reindex_tables = _finding_tables(
        before_findings,
        metrics={"index_to_heap_ratio"},
    )
    if vacuum_tables:
        vacuum_analyze_storage_footprint_tables(session, table_names=vacuum_tables)
    if initial_reindex_tables:
        reindex_storage_footprint_tables(session, table_names=initial_reindex_tables)

    post_vacuum = storage_footprint(session)
    post_vacuum_findings = list(post_vacuum.get("health_findings") or [])
    second_pass_reindex_tables = tuple(
        table_name
        for table_name in _finding_tables(
            post_vacuum_findings,
            metrics={"index_to_heap_ratio"},
        )
        if table_name not in set(initial_reindex_tables)
    )
    if second_pass_reindex_tables:
        reindex_storage_footprint_tables(
            session,
            table_names=second_pass_reindex_tables,
        )

    after = storage_footprint(session)
    reindex_tables = tuple(
        sorted(set(initial_reindex_tables) | set(second_pass_reindex_tables))
    )
    return {
        "vacuum_tables": list(vacuum_tables),
        "reindex_tables": list(reindex_tables),
        "second_pass_reindex_tables": list(second_pass_reindex_tables),
        "before_health_findings": before_findings,
        "post_vacuum_health_findings": post_vacuum_findings,
        "after_health_findings": list(after.get("health_findings") or []),
        "before_database_mib": before.get("database_mib"),
        "after_database_mib": after.get("database_mib"),
    }


def _finding_tables(
    findings: list[dict[str, Any]],
    *,
    metrics: set[str],
) -> tuple[str, ...]:
    tables = {
        str(finding.get("table"))
        for finding in findings
        if finding.get("table") and str(finding.get("metric") or "") in metrics
    }
    return tuple(sorted(tables))


__all__ = ["run_post_rollback_storage_maintenance"]
